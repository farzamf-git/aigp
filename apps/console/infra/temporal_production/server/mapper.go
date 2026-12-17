package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"regexp"
	"time"

	"go.temporal.io/server/common/authorization"
)

type Grant struct {
	Fingerprint string            `json:"fingerprint_sha256"`
	Namespaces  map[string]string `json:"namespaces"`
	Bootstrap   bool              `json:"bootstrap"`
	IssuedAt    time.Time         `json:"issued_at"`
	ExpiresAt   time.Time         `json:"expires_at"`
}

type Policy struct {
	Schema string  `json:"schema"`
	Grants []Grant `json:"grants"`
}

type CertificateMapper struct {
	grants map[string]Grant
	now    func() time.Time
}

var namespaceName = regexp.MustCompile(`^[a-z][a-z0-9-]{2,127}$`)
var fingerprintName = regexp.MustCompile(`^[a-f0-9]{64}$`)

func parsePolicy(raw []byte) (*CertificateMapper, error) {
	if len(raw) == 0 || len(raw) > 65536 {
		return nil, errors.New("bounded certificate policy required")
	}
	if err := uniqueJSON(json.NewDecoder(bytes.NewReader(raw)), 0); err != nil {
		return nil, errors.New("unique bounded JSON certificate policy required")
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	var policy Policy
	if err := decoder.Decode(&policy); err != nil {
		return nil, errors.New("invalid certificate policy")
	}
	if err := decoder.Decode(new(any)); err != io.EOF {
		return nil, errors.New("one certificate policy object required")
	}
	if policy.Schema != "aigp.temporal.certificate-policy.v1" || len(policy.Grants) == 0 || len(policy.Grants) > 128 {
		return nil, errors.New("unsupported certificate policy")
	}
	mapper := &CertificateMapper{grants: make(map[string]Grant), now: time.Now}
	for _, grant := range policy.Grants {
		if !fingerprintName.MatchString(grant.Fingerprint) || !grant.ExpiresAt.After(grant.IssuedAt) {
			return nil, errors.New("exact certificate fingerprint and expiry required")
		}
		if _, exists := mapper.grants[grant.Fingerprint]; exists {
			return nil, errors.New("duplicate certificate grant")
		}
		if grant.Bootstrap {
			if len(grant.Namespaces) == 0 || len(grant.Namespaces) > 64 || grant.ExpiresAt.Sub(grant.IssuedAt) > 30*time.Minute {
				return nil, errors.New("bootstrap grant requires exact namespaces and expires within thirty minutes")
			}
		} else if len(grant.Namespaces) == 0 || len(grant.Namespaces) > 64 || grant.ExpiresAt.Sub(grant.IssuedAt) > 31*24*time.Hour {
			return nil, errors.New("bounded namespace grants required")
		}
		for namespace, role := range grant.Namespaces {
			if !namespaceName.MatchString(namespace) || (role != "reader" && role != "writer" && role != "admin") {
				return nil, errors.New("exact namespace and supported role required")
			}
			if grant.Bootstrap && role != "admin" {
				return nil, errors.New("bootstrap grant is exact namespace administration only")
			}
		}
		mapper.grants[grant.Fingerprint] = grant
	}
	return mapper, nil
}

func uniqueJSON(decoder *json.Decoder, depth int) error {
	if depth > 8 {
		return errors.New("JSON nesting exceeds limit")
	}
	token, err := decoder.Token()
	if err != nil {
		return err
	}
	switch token {
	case json.Delim('{'):
		keys := map[string]bool{}
		for decoder.More() {
			key, err := decoder.Token()
			if err != nil {
				return err
			}
			name, ok := key.(string)
			if !ok || keys[name] {
				return errors.New("duplicate JSON field")
			}
			keys[name] = true
			if err := uniqueJSON(decoder, depth+1); err != nil {
				return err
			}
		}
		_, err = decoder.Token()
	case json.Delim('['):
		for decoder.More() {
			if err := uniqueJSON(decoder, depth+1); err != nil {
				return err
			}
		}
		_, err = decoder.Token()
	}
	return err
}

func (*CertificateMapper) AuthInfoRequired() bool { return false }

func (m *CertificateMapper) GetClaims(info *authorization.AuthInfo) (*authorization.Claims, error) {
	// VerifiedChains is populated by TLS only after the listener verifies the
	// client chain. CN, JWT and unverified PeerCertificates never confer authority.
	if info == nil || info.TLSConnection == nil || len(info.TLSConnection.State.PeerCertificates) == 0 ||
		len(info.TLSConnection.State.VerifiedChains) == 0 || info.AuthToken != "" {
		return nil, errors.New("verified mutual TLS identity required")
	}
	leaf := info.TLSConnection.State.PeerCertificates[0]
	verified := false
	for _, chain := range info.TLSConnection.State.VerifiedChains {
		if len(chain) != 0 && chain[0].Equal(leaf) {
			verified = true
		}
	}
	now := m.now().UTC()
	if !verified || now.Before(leaf.NotBefore) || !now.Before(leaf.NotAfter) {
		return nil, errors.New("verified current certificate required")
	}
	hash := sha256.Sum256(leaf.Raw)
	fingerprint := hex.EncodeToString(hash[:])
	grant, ok := m.grants[fingerprint]
	if !ok || now.Before(grant.IssuedAt) || !now.Before(grant.ExpiresAt) {
		return nil, errors.New("certificate has no current exact grant")
	}
	claims := &authorization.Claims{Subject: "certificate-sha256:" + fingerprint, AuthType: "mtls",
		Namespaces: make(map[string]authorization.Role)}
	for namespace, role := range grant.Namespaces {
		switch role {
		case "reader":
			claims.Namespaces[namespace] = authorization.RoleReader
		case "writer":
			claims.Namespaces[namespace] = authorization.RoleWriter
		case "admin":
			claims.Namespaces[namespace] = authorization.RoleAdmin
		default:
			return nil, fmt.Errorf("unsupported namespace role")
		}
	}
	return claims, nil
}
