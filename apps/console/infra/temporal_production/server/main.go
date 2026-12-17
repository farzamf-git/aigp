package main

import (
	"bytes"
	"fmt"
	"os"
	"os/signal"
	"syscall"

	"go.temporal.io/server/common/authorization"
	"go.temporal.io/server/common/config"
	"go.temporal.io/server/temporal"
	"gopkg.in/yaml.v3"
)

func secureConfig(cfg *config.Config) error {
	for _, group := range []config.GroupTLS{cfg.Global.TLS.Frontend, cfg.Global.TLS.Internode} {
		if !group.Server.RequireClientAuth || group.Server.CertFile == "" || group.Server.KeyFile == "" ||
			len(group.Server.ClientCAFiles) == 0 || group.Client.DisableHostVerification ||
			group.Client.ServerName == "" || len(group.Client.RootCAFiles) == 0 {
			return fmt.Errorf("mandatory verified frontend and internode mutual TLS required")
		}
	}
	if _, ok := cfg.Services["internal-frontend"]; !ok {
		return fmt.Errorf("private internal frontend required for system workers")
	}
	for _, store := range cfg.Persistence.DataStores {
		if store.SQL == nil || store.SQL.PluginName != "postgres12" || store.SQL.TLS == nil ||
			store.SQL.User != "aigp_runtime" ||
			!store.SQL.TLS.Enabled || !store.SQL.TLS.EnableHostVerification ||
			store.SQL.TLS.CaFile == "" || store.SQL.TLS.ServerName == "" {
			return fmt.Errorf("verified RDS PostgreSQL persistence required")
		}
	}
	return cfg.Validate()
}

func run() error {
	raw, err := os.ReadFile("/run/aigp/config.yaml")
	if err != nil {
		return fmt.Errorf("server configuration unavailable")
	}
	var cfg config.Config
	decoder := yaml.NewDecoder(bytes.NewReader(raw))
	decoder.KnownFields(true)
	if err = decoder.Decode(&cfg); err != nil {
		return fmt.Errorf("server configuration invalid")
	}
	if err = secureConfig(&cfg); err != nil {
		return err
	}
	raw, err = os.ReadFile("/run/aigp/certificate-policy.json")
	if err != nil {
		return fmt.Errorf("certificate policy unavailable")
	}
	mapper, err := parsePolicy(raw)
	if err != nil {
		return err
	}
	interrupt := make(chan any, 1)
	signals := make(chan os.Signal, 1)
	signal.Notify(signals, syscall.SIGTERM, syscall.SIGINT)
	go func() { <-signals; interrupt <- struct{}{} }()
	services := append(append([]string{}, temporal.DefaultServices...), "internal-frontend")
	server, err := temporal.NewServer(temporal.WithConfig(&cfg), temporal.ForServices(services),
		temporal.WithAuthorizer(authorization.NewDefaultAuthorizer()),
		temporal.WithClaimMapper(func(*config.Config) authorization.ClaimMapper { return mapper }),
		temporal.InterruptOn(interrupt))
	if err != nil {
		return fmt.Errorf("Temporal initialization failed")
	}
	defer server.Stop()
	return server.Start()
}

func main() {
	if err := run(); err != nil {
		// Never print configuration, database passwords or private key material.
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
