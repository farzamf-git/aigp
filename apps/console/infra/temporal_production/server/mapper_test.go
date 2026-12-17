package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/hex"
	"encoding/json"
	"math/big"
	"testing"
	"time"

	"go.temporal.io/server/common/authorization"
	"google.golang.org/grpc/credentials"
)

func certificate(t *testing.T, now time.Time) *x509.Certificate {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "same-untrusted-cn"},
		NotBefore: now.Add(-time.Minute), NotAfter: now.Add(time.Hour)}
	raw, err := x509.CreateCertificate(rand.Reader, template, template, key.Public(), key)
	if err != nil {
		t.Fatal(err)
	}
	cert, err := x509.ParseCertificate(raw)
	if err != nil {
		t.Fatal(err)
	}
	return cert
}

func info(cert *x509.Certificate) *authorization.AuthInfo {
	return &authorization.AuthInfo{TLSConnection: &credentials.TLSInfo{State: tls.ConnectionState{
		PeerCertificates: []*x509.Certificate{cert}, VerifiedChains: [][]*x509.Certificate{{cert}}}}}
}

func mapperFor(t *testing.T, cert *x509.Certificate, now time.Time, bootstrap bool) *CertificateMapper {
	t.Helper()
	fingerprint := sha256.Sum256(cert.Raw)
	grant := Grant{Fingerprint: hex.EncodeToString(fingerprint[:]), IssuedAt: now.Add(-time.Minute),
		ExpiresAt: now.Add(10 * time.Minute), Bootstrap: bootstrap}
	if bootstrap {
		grant.Namespaces = map[string]string{"aigp-application-a": "admin"}
	} else {
		grant.Namespaces = map[string]string{"aigp-application-a": "reader"}
	}
	raw, _ := json.Marshal(Policy{Schema: "aigp.temporal.certificate-policy.v1", Grants: []Grant{grant}})
	mapper, err := parsePolicy(raw)
	if err != nil {
		t.Fatal(err)
	}
	mapper.now = func() time.Time { return now }
	return mapper
}

func TestVerifiedFingerprintCannotBeReplacedByCNOrToken(t *testing.T) {
	now := time.Now().UTC()
	cert := certificate(t, now)
	mapper := mapperFor(t, cert, now, false)
	if _, err := mapper.GetClaims(info(cert)); err != nil {
		t.Fatal(err)
	}
	for _, denied := range []*authorization.AuthInfo{nil, {}, {TLSSubject: &cert.Subject},
		{AuthToken: "claimed-admin"}, info(certificate(t, now))} {
		if _, err := mapper.GetClaims(denied); err == nil {
			t.Fatal("unverified/unknown certificate identity authorized")
		}
	}
	unverified := info(cert)
	unverified.TLSConnection.State.VerifiedChains = nil
	if _, err := mapper.GetClaims(unverified); err == nil {
		t.Fatal("unverified TLS chain authorized")
	}
	mismatch := info(cert)
	mismatch.TLSConnection.State.VerifiedChains = [][]*x509.Certificate{{certificate(t, now)}}
	if _, err := mapper.GetClaims(mismatch); err == nil {
		t.Fatal("unrelated verified chain authorized")
	}
	token := info(cert)
	token.AuthToken = "admin"
	if _, err := mapper.GetClaims(token); err == nil {
		t.Fatal("alternate token authority accepted")
	}
}

func TestNativeDefaultAuthorizerEnforcesExactNamespaceAndRole(t *testing.T) {
	now := time.Now().UTC()
	cert := certificate(t, now)
	mapper := mapperFor(t, cert, now, false)
	claims, err := mapper.GetClaims(info(cert))
	if err != nil {
		t.Fatal(err)
	}
	if claims.System != 0 {
		t.Fatal("persistent client received cluster authority")
	}
	authorizer := authorization.NewDefaultAuthorizer()
	for _, check := range []struct {
		namespace, method string
		allow             bool
	}{
		{"aigp-application-a", "DescribeNamespace", true},
		{"aigp-application-b", "DescribeNamespace", false},
		{"aigp-application-a", "StartWorkflowExecution", false},
		{"aigp-application-a", "RegisterNamespace", false},
		{"", "ListNamespaces", false},
	} {
		result, err := authorizer.Authorize(context.Background(), claims, &authorization.CallTarget{
			Namespace: check.namespace, APIName: "/temporal.api.workflowservice.v1.WorkflowService/" + check.method})
		if err != nil || (result.Decision == authorization.DecisionAllow) != check.allow {
			t.Fatalf("native default authorization mismatch for %s/%s: %v %v", check.namespace, check.method, result, err)
		}
	}
}

func TestBootstrapGrantExpiresAndCannotBePersistent(t *testing.T) {
	now := time.Now().UTC()
	cert := certificate(t, now)
	mapper := mapperFor(t, cert, now, true)
	claims, err := mapper.GetClaims(info(cert))
	if err != nil || claims.System != authorization.RoleUndefined || claims.Namespaces["aigp-application-a"] != authorization.RoleAdmin {
		t.Fatal("bounded bootstrap grant unavailable", err)
	}
	authorizer := authorization.NewDefaultAuthorizer()
	for _, check := range []struct {
		namespace, method string
		allow             bool
	}{
		{"aigp-application-a", "RegisterNamespace", true},
		{"aigp-application-b", "RegisterNamespace", false},
		{"", "ListNamespaces", false},
	} {
		result, err := authorizer.Authorize(context.Background(), claims, &authorization.CallTarget{
			Namespace: check.namespace, APIName: "/temporal.api.workflowservice.v1.WorkflowService/" + check.method})
		if err != nil || (result.Decision == authorization.DecisionAllow) != check.allow {
			t.Fatal("bootstrap escaped exact namespace authority", check, result, err)
		}
	}
	mapper.now = func() time.Time { return now.Add(11 * time.Minute) }
	if _, err := mapper.GetClaims(info(cert)); err == nil {
		t.Fatal("expired bootstrap certificate grant authorized")
	}
	hash := sha256.Sum256(cert.Raw)
	grant := Grant{Fingerprint: hex.EncodeToString(hash[:]), Bootstrap: true,
		Namespaces: map[string]string{"aigp-application-a": "admin"}, IssuedAt: now, ExpiresAt: now.Add(time.Hour)}
	raw, _ := json.Marshal(Policy{Schema: "aigp.temporal.certificate-policy.v1", Grants: []Grant{grant}})
	if _, err := parsePolicy(raw); err == nil {
		t.Fatal("unbounded bootstrap authority accepted")
	}
}

func TestPolicyRejectsWildcardsUnknownFieldsAndDuplicateKeys(t *testing.T) {
	for _, raw := range []string{
		`{"schema":"aigp.temporal.certificate-policy.v1","grants":[]}`,
		`{"schema":"aigp.temporal.certificate-policy.v1","schema":"other","grants":[]}`,
		`{"schema":"aigp.temporal.certificate-policy.v1","grants":[],"system":"admin"}`,
		`{"schema":"aigp.temporal.certificate-policy.v1","grants":[]} {"extra":true}`,
	} {
		if _, err := parsePolicy([]byte(raw)); err == nil {
			t.Fatal("invalid policy authorized")
		}
	}
}
