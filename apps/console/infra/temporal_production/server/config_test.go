package main

import (
	"bytes"
	"os"
	"testing"

	"go.temporal.io/server/common/config"
	"gopkg.in/yaml.v3"
)

func generatedConfig(t *testing.T) config.Config {
	t.Helper()
	raw, err := os.ReadFile("testdata/generated-config.json")
	if err != nil {
		t.Fatal(err)
	}
	decoder := yaml.NewDecoder(bytes.NewReader(raw))
	decoder.KnownFields(true)
	var cfg config.Config
	if err := decoder.Decode(&cfg); err != nil {
		t.Fatal("actual Python-produced configuration differs from pinned native Go schema", err)
	}
	return cfg
}

func TestGeneratedConfigMatchesPinnedServerAndRejectsPlaintextOrMigrationIdentity(t *testing.T) {
	cfg := generatedConfig(t)
	if err := secureConfig(&cfg); err != nil {
		t.Fatal(err)
	}
	cfg.Global.TLS.Frontend.Server.RequireClientAuth = false
	if err := secureConfig(&cfg); err == nil {
		t.Fatal("frontend without mTLS accepted")
	}
	cfg = generatedConfig(t)
	cfg.Global.TLS.Internode.Client.DisableHostVerification = true
	if err := secureConfig(&cfg); err == nil {
		t.Fatal("unverified internode accepted")
	}
	cfg = generatedConfig(t)
	store := cfg.Persistence.DataStores["default"]
	store.SQL.User = "aigp_migration"
	if err := secureConfig(&cfg); err == nil {
		t.Fatal("runtime with migration database authority accepted")
	}
	cfg = generatedConfig(t)
	cfg.Persistence.DataStores["visibility"].SQL.TLS.Enabled = false
	if err := secureConfig(&cfg); err == nil {
		t.Fatal("plaintext visibility store accepted")
	}
	cfg = generatedConfig(t)
	delete(cfg.Services, "internal-frontend")
	if err := secureConfig(&cfg); err == nil {
		t.Fatal("system workers without private internal frontend accepted")
	}
}
