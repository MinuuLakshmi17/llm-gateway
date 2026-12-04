"""OpenTelemetry tracing.

The OTLP exporter is used only when OTEL_EXPORTER_OTLP_ENDPOINT is set.
Without an endpoint, tracing is a no-op and startup never fails.
Imports are guarded so a missing OTel install cannot break the gateway.
"""

from contextlib import contextmanager


def setup_tracing(endpoint):
    """Return a tracer. No-op tracer when no endpoint is configured."""
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider

        if not endpoint:
            return trace.NoOpTracerProvider().get_tracer("llm-gateway")
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.trace import BatchSpanProcessor

        provider = TracerProvider()
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint))
        )
        trace.set_tracer_provider(provider)
        return provider.get_tracer("llm-gateway")
    except Exception:
        try:
            from opentelemetry import trace

            return trace.NoOpTracerProvider().get_tracer("llm-gateway")
        except Exception:
            return None


@contextmanager
def span(tracer, name, attributes=None):
    """Start a span, or yield a dummy when tracing is unavailable."""
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(name) as active:
        if attributes:
            for key, value in attributes.items():
                active.set_attribute(key, value)
        yield active
