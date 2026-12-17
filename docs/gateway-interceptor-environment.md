# Gateway interceptor environment (F5.3)

One row per environment variable of each shared Gateway Lambda in
`apps/console/infra/templates/shared-interceptors.yaml`. A template test
(`test_interceptor_env_table_matches_template`) fails when the two differ. No
Lambda receives a secret through its environment.

| Function | Variable | Source parameter | Secret |
|---|---|---|---|
| RequestFunction | `AIGP_CONSOLE_MANIFEST_BUCKET` | `ApprovedConfigurationBucket` | no |
| RequestFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_APPLICATION` | `AppConfigApplicationId` | no |
| RequestFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_ENVIRONMENT` | `ApprovedConfigurationEnvironmentId` | no |
| RequestFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_PROFILE` | `ApprovedConfigurationProfileId` | no |
| RequestFunction | `AIGP_GATEWAY_APPCONFIG_APPLICATION` | `AppConfigApplicationId` | no |
| RequestFunction | `AIGP_GATEWAY_HEAD_ENVIRONMENT` | `HeadEnvironmentId` | no |
| RequestFunction | `AIGP_GATEWAY_HEAD_PROFILE` | `HeadProfileId` | no |
| RequestFunction | `AIGP_GATEWAY_OVERRIDES_ENVIRONMENT` | `OverridesEnvironmentId` | no |
| RequestFunction | `AIGP_GATEWAY_OVERRIDES_PROFILE` | `OverridesProfileId` | no |
| ResponseFunction | `AIGP_CONSOLE_MANIFEST_BUCKET` | `ApprovedConfigurationBucket` | no |
| ResponseFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_APPLICATION` | `AppConfigApplicationId` | no |
| ResponseFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_ENVIRONMENT` | `ApprovedConfigurationEnvironmentId` | no |
| ResponseFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_PROFILE` | `ApprovedConfigurationProfileId` | no |
| ResponseFunction | `AIGP_GATEWAY_APPCONFIG_APPLICATION` | `AppConfigApplicationId` | no |
| ResponseFunction | `AIGP_GATEWAY_HEAD_ENVIRONMENT` | `HeadEnvironmentId` | no |
| ResponseFunction | `AIGP_GATEWAY_HEAD_PROFILE` | `HeadProfileId` | no |
| ResponseFunction | `AIGP_GATEWAY_OVERRIDES_ENVIRONMENT` | `OverridesEnvironmentId` | no |
| ResponseFunction | `AIGP_GATEWAY_OVERRIDES_PROFILE` | `OverridesProfileId` | no |
| ResponseFunction | `AIGP_GATEWAY_OBSERVATION_QUEUE_URL` | `ObservationQueue` | no |
| ObservationFunction | `AIGP_CONSOLE_MANIFEST_BUCKET` | `ApprovedConfigurationBucket` | no |
| ObservationFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_APPLICATION` | `AppConfigApplicationId` | no |
| ObservationFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_ENVIRONMENT` | `ApprovedConfigurationEnvironmentId` | no |
| ObservationFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_PROFILE` | `ApprovedConfigurationProfileId` | no |
| ObservationFunction | `AIGP_GATEWAY_APPCONFIG_APPLICATION` | `AppConfigApplicationId` | no |
| ObservationFunction | `AIGP_GATEWAY_HEAD_ENVIRONMENT` | `HeadEnvironmentId` | no |
| ObservationFunction | `AIGP_GATEWAY_HEAD_PROFILE` | `HeadProfileId` | no |
| ObservationFunction | `AIGP_GATEWAY_OVERRIDES_ENVIRONMENT` | `OverridesEnvironmentId` | no |
| ObservationFunction | `AIGP_GATEWAY_OVERRIDES_PROFILE` | `OverridesProfileId` | no |
| ReconcileFunction | `AIGP_CONSOLE_MANIFEST_BUCKET` | `ApprovedConfigurationBucket` | no |
| ReconcileFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_APPLICATION` | `AppConfigApplicationId` | no |
| ReconcileFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_ENVIRONMENT` | `ApprovedConfigurationEnvironmentId` | no |
| ReconcileFunction | `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_PROFILE` | `ApprovedConfigurationProfileId` | no |
| ReconcileFunction | `AIGP_GATEWAY_APPCONFIG_APPLICATION` | `AppConfigApplicationId` | no |
| ReconcileFunction | `AIGP_GATEWAY_HEAD_ENVIRONMENT` | `HeadEnvironmentId` | no |
| ReconcileFunction | `AIGP_GATEWAY_HEAD_PROFILE` | `HeadProfileId` | no |
| ReconcileFunction | `AIGP_GATEWAY_OVERRIDES_ENVIRONMENT` | `OverridesEnvironmentId` | no |
| ReconcileFunction | `AIGP_GATEWAY_OVERRIDES_PROFILE` | `OverridesProfileId` | no |

`AIGP_GATEWAY_APPCONFIG_POLL_SECONDS` is optional (default 45, allowed 15 to 45;
`override_reader.py` `POLL_SECONDS` and `MIN_POLL_SECONDS`) and is not set by
the template. What each function does with these values:
[Gateway interceptors](architecture/gateway-interceptors.md).
