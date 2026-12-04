"""Model routing and provider failover.

routing.yaml maps each model to an ordered provider chain. The router
tries each provider in order and fails over on retryable provider errors
(HTTP 5xx, timeout, connection error, provider 429). If every provider
fails, the last error is raised so the gateway can answer 502.
"""

import yaml

from .providers.base import ProviderError


def load_routing(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    models = data.get("models", {})
    return {model: list(chain) for model, chain in models.items()}


class Router:
    def __init__(self, providers, routes, on_failover=None, on_provider_error=None):
        self.providers = providers
        self.routes = routes
        self.on_failover = on_failover
        self.on_provider_error = on_provider_error

    def chain_for(self, model: str):
        chain = self.routes.get(model)
        if chain is None:
            raise ValueError(f"unknown model: {model}")
        return chain

    async def route(self, model, messages, max_tokens, temperature):
        chain = self.chain_for(model)
        attempts = 0
        last_error = None
        for index, provider_name in enumerate(chain):
            provider = self.providers.get(provider_name)
            if provider is None:
                last_error = ProviderError(
                    f"provider {provider_name} is not configured", provider_name)
                if self.on_provider_error:
                    self.on_provider_error(provider_name)
                continue
            attempts += 1
            try:
                response = await provider.chat(messages, model, max_tokens, temperature)
                return response, provider_name, attempts
            except ProviderError as exc:
                last_error = exc
                if self.on_provider_error:
                    self.on_provider_error(provider_name)
                if not exc.retryable:
                    raise
                # A failover counts only when another provider follows.
                if index < len(chain) - 1 and self.on_failover:
                    self.on_failover(provider_name, model)
                continue
        raise ProviderError(
            f"all providers failed for model {model}: {last_error}",
            last_error.provider if last_error else "unknown")
