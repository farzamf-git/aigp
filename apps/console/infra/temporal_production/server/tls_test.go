package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"io"
	"math/big"
	"net"
	"testing"
	"time"

	"go.temporal.io/server/common/authorization"
	"google.golang.org/grpc/credentials"
)

func tlsIdentity(t *testing.T, parent *x509.Certificate, parentKey *ecdsa.PrivateKey, ca bool, server bool) (tls.Certificate, *x509.Certificate, *ecdsa.PrivateKey) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	serial, err := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 120))
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now().UTC()
	template := &x509.Certificate{SerialNumber: serial, Subject: pkix.Name{CommonName: "same-cn-is-not-authority"},
		NotBefore: now.Add(-time.Minute), NotAfter: now.Add(time.Hour), BasicConstraintsValid: true, IsCA: ca,
		KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}}
	if ca {
		template.KeyUsage |= x509.KeyUsageCertSign
		template.ExtKeyUsage = nil
	}
	if server {
		template.DNSNames = []string{"localhost"}
		template.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}
	}
	if parent == nil {
		parent, parentKey = template, key
	}
	raw, err := x509.CreateCertificate(rand.Reader, template, parent, key.Public(), parentKey)
	if err != nil {
		t.Fatal(err)
	}
	cert, err := x509.ParseCertificate(raw)
	if err != nil {
		t.Fatal(err)
	}
	keyBytes, err := x509.MarshalECPrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	identity, err := tls.X509KeyPair(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: raw}),
		pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: keyBytes}))
	if err != nil {
		t.Fatal(err)
	}
	return identity, cert, key
}

func TestNativeTLSListenerRejectsMissingWrongCAAndUnknownSameCNCertificates(t *testing.T) {
	_, ca, caKey := tlsIdentity(t, nil, nil, true, false)
	server, _, _ := tlsIdentity(t, ca, caKey, false, true)
	approved, approvedLeaf, _ := tlsIdentity(t, ca, caKey, false, false)
	unknown, _, _ := tlsIdentity(t, ca, caKey, false, false)
	_, foreignCA, foreignKey := tlsIdentity(t, nil, nil, true, false)
	foreign, _, _ := tlsIdentity(t, foreignCA, foreignKey, false, false)
	pool := x509.NewCertPool()
	pool.AddCert(ca)
	mapper := mapperFor(t, approvedLeaf, time.Now().UTC(), false)
	listener, err := tls.Listen("tcp", "127.0.0.1:0", &tls.Config{MinVersion: tls.VersionTLS12,
		Certificates: []tls.Certificate{server}, ClientCAs: pool, ClientAuth: tls.RequireAndVerifyClientCert})
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	done := make(chan struct{})
	go func() {
		defer close(done)
		for {
			connection, err := listener.Accept()
			if err != nil {
				return
			}
			func() {
				defer connection.Close()
				tlsConnection := connection.(*tls.Conn)
				tlsConnection.SetDeadline(time.Now().Add(3 * time.Second))
				if tlsConnection.Handshake() != nil {
					return
				}
				if _, err := mapper.GetClaims(&authorization.AuthInfo{TLSConnection: &credentials.TLSInfo{
					State: tlsConnection.ConnectionState()}}); err != nil {
					return
				}
				connection.Write([]byte("approved"))
			}()
		}
	}()
	for _, check := range []struct {
		label string
		cert  []tls.Certificate
		allow bool
	}{
		{"missing certificate", nil, false},
		{"foreign CA", []tls.Certificate{foreign}, false},
		{"same CN but unknown fingerprint", []tls.Certificate{unknown}, false},
		{"approved exact fingerprint", []tls.Certificate{approved}, true},
	} {
		client, err := tls.DialWithDialer(&net.Dialer{Timeout: 3 * time.Second}, "tcp", listener.Addr().String(),
			&tls.Config{MinVersion: tls.VersionTLS12, RootCAs: pool, ServerName: "localhost", Certificates: check.cert})
		allowed := false
		if err == nil {
			client.SetDeadline(time.Now().Add(3 * time.Second))
			raw, readErr := io.ReadAll(client)
			allowed = readErr == nil && string(raw) == "approved"
			client.Close()
		}
		if allowed != check.allow {
			t.Fatal("native TLS authorization mismatch", check.label, err)
		}
	}
	listener.Close()
	<-done
}
