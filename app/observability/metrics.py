"""Dependency-free Prometheus text-format metrics.

Implements just enough of the Prometheus exposition format to be scraped by
a real Prometheus/Grafana agent, with zero runtime dependencies:

- ``certus_http_requests_total{method,path,status}`` counter
- ``certus_http_request_duration_seconds`` histogram (fixed buckets)
- ``certus_pipeline_stage_duration_seconds{stage}`` histogram (fed by
  ``record_pipeline_stage`` — the orchestrator calls it per stage)

Every sample stores its own metric name, so any number of counters and
histograms coexist in one registry. Thread-safety is provided by a lock; the
registry is process-local (fine for a single replica, which is the v0
deployment shape). ``reset()`` exists so tests get a clean slate.
"""

from __future__ import annotations

import threading

#: Prometheus default latency buckets (seconds).
DEFAULT_BUCKETS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)

_ESCAPE = str.maketrans({"\\": "\\\\", '"': '\\"', "\n": "\\n"})


def _quote(value: str) -> str:
    return '"' + value.translate(_ESCAPE) + '"'


def _labels_key(labels: dict[str, str]) -> tuple[str, str]:
    return tuple(sorted(labels.items()))


def _render_labels(key: tuple[str, str]) -> str:
    parts = ", ".join(f"{k}={_quote(v)}" for k, v in key)
    return "{" + parts + "}" if parts else ""


class MetricsRegistry:
    """Minimal in-memory Prometheus registry (counters + histograms)."""

    def __init__(self, buckets: tuple[float, ...] = DEFAULT_BUCKETS) -> None:
        self._lock = threading.Lock()
        self._buckets = buckets
        # name -> label-key -> count
        self._counters: dict[str, dict[tuple[str, str], int]] = {}
        # name -> label-key -> (bucket_counts, sum, count)
        self._histograms: dict[str, dict[tuple[str, str], tuple[list[int], float, int]]] = {}

    def reset(self) -> None:
        """Drop all recorded samples (test isolation / runtime reset)."""
        with self._lock:
            self._counters.clear()
            self._histograms.clear()

    # -- counters ----------------------------------------------------------
    def inc_counter(self, name: str, labels: dict[str, str], amount: int = 1) -> None:
        key = _labels_key(labels)
        with self._lock:
            series = self._counters.setdefault(name, {})
            series[key] = series.get(key, 0) + amount

    # -- histograms --------------------------------------------------------
    def observe(self, name: str, labels: dict[str, str], value: float) -> None:
        key = _labels_key(labels)
        with self._lock:
            series = self._histograms.setdefault(name, {})
            bucket_counts, total_sum, count = series.get(key, ([0] * len(self._buckets), 0.0, 0))
            for i, upper in enumerate(self._buckets):
                if value <= upper:
                    bucket_counts[i] += 1
            total_sum += value
            count += 1
            series[key] = (bucket_counts, total_sum, count)

    # -- rendering ---------------------------------------------------------
    def render(self) -> str:
        """Render the full exposition text."""
        lines: list[str] = []
        with self._lock:
            for name, series in sorted(self._counters.items()):
                lines.append(f"# HELP {name} Counter metric.")
                lines.append(f"# TYPE {name} counter")
                for key, value in series.items():
                    lines.append(f"{name}{_render_labels(key)} {value}")

            for name, series in sorted(self._histograms.items()):
                lines.append(f"# HELP {name} Histogram metric.")
                lines.append(f"# TYPE {name} histogram")
                self._render_histogram(lines, name, series)
        return "\n".join(lines) + "\n"

    def _render_histogram(
        self,
        lines: list[str],
        name: str,
        series: dict[tuple[str, str], tuple[list[int], float, int]],
    ) -> None:
        for key, (bucket_counts, total_sum, count) in series.items():
            cumulative = 0
            for upper, bucket_count in zip(self._buckets, bucket_counts, strict=True):
                cumulative += bucket_count
                # The `le` label lives INSIDE the label set (valid Prometheus
                # syntax): {method="GET", ..., le="0.005"}.
                le_key = tuple(sorted([*list(key), ("le", str(upper))]))
                lines.append(f"{name}_bucket{_render_labels(le_key)} {cumulative}")
            le_inf_key = tuple(sorted([*list(key), ("le", "+Inf")]))
            lines.append(f"{name}_bucket{_render_labels(le_inf_key)} {count}")
            lines.append(f"{name}_sum{_render_labels(key)} {total_sum:.6f}")
            lines.append(f"{name}_count{_render_labels(key)} {count}")


#: Process-wide default registry.
registry = MetricsRegistry()


def record_http_request(
    *,
    method: str,
    path: str,
    status: int,
    duration_seconds: float,
) -> None:
    """Record one HTTP request on the default registry."""
    labels = {"method": method, "path": path, "status": str(status)}
    registry.inc_counter("certus_http_requests_total", labels)
    registry.observe("certus_http_request_duration_seconds", labels, duration_seconds)


def record_pipeline_stage(stage: str, duration_seconds: float) -> None:
    """Record one pipeline-stage execution (called by the orchestrator)."""
    registry.observe(
        "certus_pipeline_stage_duration_seconds",
        {"stage": stage},
        duration_seconds,
    )


def render_metrics(custom_registry: MetricsRegistry | None = None) -> str:
    """Render metrics text for the /metrics endpoint."""
    return (custom_registry or registry).render()


__all__ = [
    "DEFAULT_BUCKETS",
    "MetricsRegistry",
    "record_http_request",
    "record_pipeline_stage",
    "registry",
    "render_metrics",
]
