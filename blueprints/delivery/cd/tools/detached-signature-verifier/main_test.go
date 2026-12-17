package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestParseArgumentsRequiresJSONOutput(t *testing.T) {
	_, err := parseArguments([]string{
		"verify",
		"--payload", "payload.json",
		"--signature-envelope", "signature.bin",
		"--aws-signer-plugin", "aws-signer",
		"--trust-policy", "trust-policy.json",
		"--trusted-identity", "arn:aws:signer:us-west-2:123456789012:/signing-profiles/example",
		"--signing-job-ref", "arn:aws:signer:us-west-2:123456789012:/signing-jobs/job",
		"--profile-version-arn",
		"arn:aws:signer:us-west-2:123456789012:/signing-profiles/example/version",
		"--output", "text",
	})
	if err == nil {
		t.Fatal("expected a non-JSON output format to be rejected")
	}
}

func TestLoadTrustPolicyRequiresExactTrustedIdentity(t *testing.T) {
	path := filepath.Join(t.TempDir(), "trust-policy.json")
	document := `{
	  "version": "1.0",
	  "trustPolicies": [{
	    "name": "application-release",
	    "registryScopes": ["agentic/release"],
	    "signatureVerification": {"level": "strict"},
	    "trustStores": ["signingAuthority:aws-signer-ts"],
	    "trustedIdentities": [
	      "arn:aws:signer:us-west-2:123456789012:/signing-profiles/approved"
	    ]
	  }]
	}`
	if err := os.WriteFile(path, []byte(document), 0o600); err != nil {
		t.Fatal(err)
	}

	if _, err := loadTrustPolicy(
		path,
		"arn:aws:signer:us-west-2:123456789012:/signing-profiles/approved",
	); err != nil {
		t.Fatalf("expected exact trusted identity to pass: %v", err)
	}
	if _, err := loadTrustPolicy(
		path,
		"arn:aws:signer:us-west-2:123456789012:/signing-profiles/substituted",
	); err == nil {
		t.Fatal("expected a substituted trusted identity to be rejected")
	}
}
