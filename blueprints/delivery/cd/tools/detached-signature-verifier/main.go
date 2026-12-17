package main

import (
	"context"
	"crypto/sha256"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	awsconfig "github.com/aws/aws-sdk-go-v2/config"
	awssignerservice "github.com/aws/aws-sdk-go-v2/service/signer"
	awsplugin "github.com/aws/aws-signer-notation-plugin/plugin"
	"github.com/notaryproject/notation-core-go/signature"
	"github.com/notaryproject/notation-core-go/signature/jws"
	"github.com/notaryproject/notation-go"
	"github.com/notaryproject/notation-go/verifier"
	"github.com/notaryproject/notation-go/verifier/trustpolicy"
	"github.com/notaryproject/notation-go/verifier/truststore"
	pluginframework "github.com/notaryproject/notation-plugin-framework-go/plugin"
	"github.com/opencontainers/go-digest"
	ocispec "github.com/opencontainers/image-spec/specs-go/v1"
)

const (
	signingJobAttribute     = "com.amazonaws.signer.signingJob"
	signingProfileAttribute = "com.amazonaws.signer.signingProfileVersion"
)

type arguments struct {
	payloadPath       string
	signaturePath     string
	pluginPath        string
	trustPolicyPath   string
	trustedIdentity   string
	signingJobRef     string
	profileVersionARN string
	output            string
}

type notaryPayload struct {
	TargetArtifact ocispec.Descriptor `json:"targetArtifact"`
}

type verificationEvidence struct {
	Verified          bool   `json:"verified"`
	RevocationStatus  string `json:"revocation_status"`
	PayloadSHA256     string `json:"payload_sha256"`
	SignatureSHA256   string `json:"signature_sha256"`
	TrustedIdentity   string `json:"trusted_identity"`
	SigningJobRef     string `json:"signing_job_ref"`
	ProfileVersionARN string `json:"profile_version_arn"`
}

type staticTrustStore struct {
	certificates []*x509.Certificate
}

func (store *staticTrustStore) GetCertificates(
	_ context.Context,
	_ truststore.Type,
	_ string,
) ([]*x509.Certificate, error) {
	return store.certificates, nil
}

type staticPluginManager struct {
	plugin pluginframework.Plugin
}

func (manager *staticPluginManager) Get(
	_ context.Context,
	name string,
) (pluginframework.Plugin, error) {
	if name != awsplugin.Name {
		return nil, fmt.Errorf("unsupported verification plugin %q", name)
	}
	return manager.plugin, nil
}

func (manager *staticPluginManager) List(_ context.Context) ([]string, error) {
	return []string{awsplugin.Name}, nil
}

func parseArguments(argv []string) (arguments, error) {
	if len(argv) == 0 || argv[0] != "verify" {
		return arguments{}, errors.New("usage: notation-go-detached-verifier verify [flags]")
	}
	flags := flag.NewFlagSet("verify", flag.ContinueOnError)
	var args arguments
	flags.StringVar(&args.payloadPath, "payload", "", "Notary payload path")
	flags.StringVar(
		&args.signaturePath,
		"signature-envelope",
		"",
		"detached JWS signature envelope path",
	)
	flags.StringVar(
		&args.pluginPath,
		"aws-signer-plugin",
		"",
		"pinned AWS Signer Notation plugin path",
	)
	flags.StringVar(&args.trustPolicyPath, "trust-policy", "", "Notation trust policy path")
	flags.StringVar(&args.trustedIdentity, "trusted-identity", "", "AWS Signer profile ARN")
	flags.StringVar(&args.signingJobRef, "signing-job-ref", "", "AWS Signer job ARN")
	flags.StringVar(
		&args.profileVersionARN,
		"profile-version-arn",
		"",
		"AWS Signer profile version ARN",
	)
	flags.StringVar(&args.output, "output", "", "output format")
	if err := flags.Parse(argv[1:]); err != nil {
		return arguments{}, err
	}
	for name, value := range map[string]string{
		"payload":             args.payloadPath,
		"signature-envelope":  args.signaturePath,
		"aws-signer-plugin":   args.pluginPath,
		"trust-policy":        args.trustPolicyPath,
		"trusted-identity":    args.trustedIdentity,
		"signing-job-ref":     args.signingJobRef,
		"profile-version-arn": args.profileVersionARN,
	} {
		if strings.TrimSpace(value) == "" {
			return arguments{}, fmt.Errorf("--%s is required", name)
		}
	}
	if args.output != "json" {
		return arguments{}, errors.New("--output must be json")
	}
	return args, nil
}

func loadTrustPolicy(path string, trustedIdentity string) (*trustpolicy.Document, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var policy trustpolicy.Document
	if err := json.Unmarshal(raw, &policy); err != nil {
		return nil, err
	}
	if len(policy.TrustPolicies) != 1 {
		return nil, errors.New("trust policy must contain exactly one statement")
	}
	statement := policy.TrustPolicies[0]
	if len(statement.TrustedIdentities) != 1 || statement.TrustedIdentities[0] != trustedIdentity {
		return nil, errors.New("trust policy is not pinned to the requested AWS Signer profile")
	}
	return &policy, nil
}

func loadRootCertificate(trustPolicyPath string) (*x509.Certificate, error) {
	path := filepath.Join(filepath.Dir(trustPolicyPath), "aws-signer-notation-root.cert")
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	block, _ := pem.Decode(raw)
	if block == nil || block.Type != "CERTIFICATE" {
		return nil, errors.New("AWS Signer root certificate is not a PEM certificate")
	}
	return x509.ParseCertificate(block.Bytes)
}

func attributeValue(info *signature.SignerInfo, key string) (string, error) {
	for _, attribute := range info.SignedAttributes.ExtendedAttributes {
		if attribute.Key == key {
			value, ok := attribute.Value.(string)
			if !ok || value == "" {
				return "", fmt.Errorf("signature attribute %q is not a string", key)
			}
			return value, nil
		}
	}
	return "", fmt.Errorf("signature attribute %q is missing", key)
}

func sha256String(value []byte) string {
	sum := sha256.Sum256(value)
	return hex.EncodeToString(sum[:])
}

func verify(ctx context.Context, args arguments) (verificationEvidence, error) {
	payloadBytes, err := os.ReadFile(args.payloadPath)
	if err != nil {
		return verificationEvidence{}, err
	}
	signatureBytes, err := os.ReadFile(args.signaturePath)
	if err != nil {
		return verificationEvidence{}, err
	}
	pluginInfo, err := os.Stat(args.pluginPath)
	if err != nil || pluginInfo.IsDir() || pluginInfo.Mode()&0o111 == 0 {
		return verificationEvidence{}, errors.New("AWS Signer Notation plugin is not executable")
	}

	var payload notaryPayload
	if err := json.Unmarshal(payloadBytes, &payload); err != nil {
		return verificationEvidence{}, err
	}
	if payload.TargetArtifact.Digest.Algorithm() != digest.SHA256 ||
		payload.TargetArtifact.Digest.Validate() != nil ||
		payload.TargetArtifact.Size <= 0 ||
		payload.TargetArtifact.MediaType == "" {
		return verificationEvidence{}, errors.New("Notary payload target descriptor is invalid")
	}

	policy, err := loadTrustPolicy(args.trustPolicyPath, args.trustedIdentity)
	if err != nil {
		return verificationEvidence{}, err
	}
	rootCertificate, err := loadRootCertificate(args.trustPolicyPath)
	if err != nil {
		return verificationEvidence{}, err
	}
	awsCfg, err := awsconfig.LoadDefaultConfig(ctx)
	if err != nil {
		return verificationEvidence{}, err
	}
	signerPlugin := awsplugin.NewAWSSigner(awssignerservice.NewFromConfig(awsCfg))
	sigVerifier, err := verifier.New(
		policy,
		&staticTrustStore{certificates: []*x509.Certificate{rootCertificate}},
		&staticPluginManager{plugin: signerPlugin},
	)
	if err != nil {
		return verificationEvidence{}, err
	}
	reference := "agentic/release@" + payload.TargetArtifact.Digest.String()
	outcome, err := sigVerifier.Verify(
		ctx,
		payload.TargetArtifact,
		signatureBytes,
		notation.VerifierVerifyOptions{
			ArtifactReference:  reference,
			SignatureMediaType: jws.MediaTypeEnvelope,
		},
	)
	if err != nil {
		return verificationEvidence{}, err
	}
	if outcome == nil || outcome.EnvelopeContent == nil {
		return verificationEvidence{}, errors.New("Notation verification returned no evidence")
	}
	jobRef, err := attributeValue(&outcome.EnvelopeContent.SignerInfo, signingJobAttribute)
	if err != nil {
		return verificationEvidence{}, err
	}
	profileVersionARN, err := attributeValue(
		&outcome.EnvelopeContent.SignerInfo,
		signingProfileAttribute,
	)
	if err != nil {
		return verificationEvidence{}, err
	}
	if jobRef != args.signingJobRef || profileVersionARN != args.profileVersionARN {
		return verificationEvidence{}, errors.New(
			"signature attributes do not match the requested signing job and profile version",
		)
	}
	return verificationEvidence{
		Verified:          true,
		RevocationStatus:  "VALID",
		PayloadSHA256:     sha256String(payloadBytes),
		SignatureSHA256:   sha256String(signatureBytes),
		TrustedIdentity:   args.trustedIdentity,
		SigningJobRef:     args.signingJobRef,
		ProfileVersionARN: args.profileVersionARN,
	}, nil
}

func main() {
	args, err := parseArguments(os.Args[1:])
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	evidence, err := verify(context.Background(), args)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	if err := json.NewEncoder(os.Stdout).Encode(evidence); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
