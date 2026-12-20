terraform {
  # 1.9+: variable validations may refer to other variables.
  required_version = ">= 1.9"

  # No required_providers: the cloud provider is chosen in its own ADR (plan section 10).
}
