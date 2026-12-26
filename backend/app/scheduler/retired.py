"""Background jobs retired on every server (ops hygiene, 2026-12-17; infra audit class 4 "redundant", design/survival.md).

A retired job stays registered (its code, its row in scheduled_jobs, its tables and data are untouched) but it is treated as switched
off everywhere: never scheduled, never chained, never run by hand, and shown as off in Admin. Settings.jobs_off() adds these names.
To bring one back, delete its line. Nothing else changes.
"""

RETIRED_JOBS: dict[str, str] = {
    "newsdesk.benchmark": "2026-12-17: reads paused (licence), it ran every 5 min for nothing",
    "newsdesk.pulse": "2026-12-17: consolidated into the intelligence loop (investigations + evidence ladder)",
    "newsdesk.pulse_metrics": "2026-12-17: skipped on every run (PULSE_OWN_METRICS off)",
    "newsdesk.x_conversion_report": "2026-12-17: skipped on every run (X_CONVERSION_REPORT off)",
    "newsdesk.metrics": "2026-12-17: replaced by newsdesk.x_history (skipped on every run)",
    "newsdesk.trending_metrics": "2026-12-17: replaced by newsdesk.x_history (skipped on every run)",
}
