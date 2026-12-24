"""Celery app and the beat schedule.

Times are UTC in cron terms but the *decision* about whether to run is made
by the market clock, not by cron: beat fires a window, the task asks Alpaca
whether the market is actually open, and skips holidays and early closes
without any hard-coded calendar.
"""

from __future__ import annotations

import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("paperpilot")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

# 14:00 and 19:30 UTC ≈ 10:00 and 15:30 ET during EST; the task re-checks the
# real clock, so a DST shift changes which minute it runs, never whether the
# market was open.
app.conf.beat_schedule = {
    "agent-run-morning": {
        "task": "apps.agent.tasks.run_scheduled_agents",
        "schedule": crontab(hour="14", minute="3", day_of_week="mon-fri"),
        "kwargs": {"slot": "morning"},
    },
    "agent-run-afternoon": {
        "task": "apps.agent.tasks.run_scheduled_agents",
        "schedule": crontab(hour="19", minute="33", day_of_week="mon-fri"),
        "kwargs": {"slot": "afternoon"},
    },
    "expire-day-orders": {
        "task": "apps.brokerage.tasks.expire_day_orders_task",
        "schedule": crontab(hour="21", minute="5", day_of_week="mon-fri"),
    },
    "end-of-day-snapshots": {
        "task": "apps.brokerage.tasks.take_end_of_day_snapshots",
        "schedule": crontab(hour="21", minute="10", day_of_week="mon-fri"),
    },
    "poll-working-orders": {
        # Belt and braces: the stream drives matching, but a reconnect gap
        # should not leave a marketable limit order sitting unfilled.
        "task": "apps.brokerage.tasks.sweep_working_orders",
        "schedule": crontab(minute="*/5", hour="14-21", day_of_week="mon-fri"),
    },
    "daily-spend-check": {
        "task": "apps.agent.tasks.check_daily_spend",
        "schedule": crontab(hour="*/2", minute="7"),
    },
}
