"""Read-only activity summaries. No UI, network, or user-content collection."""
from datetime import date, datetime, time, timedelta


def split_hours(started, ended, seconds):
    """Allocate active seconds across local calendar hours, including midnight."""
    if seconds <= 0:
        return
    span = (ended - started).total_seconds()
    if span <= 0:
        ended = started + timedelta(seconds=seconds)
        span = seconds
    cursor = started
    while cursor < ended:
        stop = min(ended, cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
        yield cursor, stop, seconds * (stop - cursor).total_seconds() / span
        cursor = stop


def load_app_activity(db, start, end):
    return db.execute(
        "SELECT day, lower(app), MAX(0, SUM(seconds)) FROM target_activity "
        "WHERE day BETWEEN ? AND ? GROUP BY day, lower(app)",
        (start.isoformat(), end.isoformat()))


def load_summary(db, start, end, live=None, live_interruption=None):
    """App and timer totals are separate overlapping measures, never additive."""
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    daily = {day.isoformat(): {"app": 0.0, "focus": 0.0, "rest": 0.0} for day in days}
    apps = {}
    app_days = {}
    for day, app, seconds in load_app_activity(db, start, end):
        if day not in daily:
            continue
        daily[day]["app"] += seconds
        apps[app] = apps.get(app, 0) + seconds
        app_days.setdefault(app, {})[day] = seconds
    lower = datetime.combine(start, time.min)
    upper = datetime.combine(end + timedelta(days=1), time.min)
    since_row = db.execute("SELECT value FROM settings WHERE key='analytics_since'").fetchone()
    since = since_row[0] if since_row else datetime.now().isoformat()
    rows = [dict(id=row[0], started=row[1], ended=row[2], phase=row[3],
                 seconds=row[4], completed=row[5], legacy=False)
            for row in db.execute(
                "SELECT id,started,ended,phase,seconds,completed FROM timer_segments "
                "WHERE started < ? AND ended >= ? ORDER BY started",
                (upper.isoformat(), lower.isoformat()))]
    if live is not None and live["started"] < upper.isoformat():
        rows = [row for row in rows if row["id"] != live["id"]]
        rows.append(dict(live, legacy=False))
    interruption_rows = [dict(id=row[0], started=row[1], ended=row[2], reason=row[3],
                              seconds=max(0, float(row[4] or 0)))
                         for row in db.execute(
                             "SELECT id,started,ended,reason,seconds FROM focus_interruptions "
                             "WHERE started >= ? AND started < ? ORDER BY started",
                             (lower.isoformat(), upper.isoformat()))]
    if live_interruption is not None:
        interruption_rows = [row for row in interruption_rows
                             if row["id"] != live_interruption["id"]]
        live_started = datetime.fromisoformat(live_interruption["started"])
        if lower <= live_started < upper:
            interruption_rows.append(live_interruption)
    # Old focus records remain available, but never overlap new timer logging.
    for started, seconds, completed in db.execute(
            "SELECT started,seconds,completed FROM focus_sessions "
            "WHERE started < ? AND started < ? "
            "AND datetime(started, '+' || seconds || ' seconds') >= datetime(?)",
            (since, upper.isoformat(), lower.isoformat())):
        try:
            ended = (datetime.fromisoformat(started) + timedelta(seconds=seconds)).isoformat()
        except (ValueError, TypeError, OverflowError):
            continue
        rows.append(dict(id=None, started=started, ended=ended, phase="focus",
                         seconds=seconds, completed=completed, legacy=True))
    hourly = [0.0] * 24
    weekday = [0.0] * 7
    segments = []
    buckets = [0, 0, 0, 0]
    completed_focus = completed_rest = 0
    for row in rows:
        try:
            started = datetime.fromisoformat(row["started"])
            ended = datetime.fromisoformat(row["ended"])
            seconds = max(0, float(row["seconds"]))
        except (TypeError, ValueError):
            continue
        phase = row["phase"]
        metric = "focus" if phase == "focus" else "rest"
        included = 0.0
        for first, last, duration in split_hours(started, ended, seconds):
            day = first.date().isoformat()
            if day not in daily:
                continue
            daily[day][metric] += duration
            included += duration
            if metric == "focus":
                hourly[first.hour] += duration
                weekday[first.weekday()] += duration
        if included <= 0:
            continue
        segments.append(dict(row, seconds=included,
                             started=max(started, lower).isoformat(),
                             ended=min(ended, upper).isoformat()))
        # Completion counts belong to the day the block actually finished.
        if row["completed"] and lower <= ended < upper:
            if metric == "focus":
                completed_focus += 1
            else:
                completed_rest += 1
        if metric == "focus":
            buckets[0 if included < 900 else 1 if included < 1800 else 2 if included < 3600 else 3] += 1
    totals = {key: sum(day[key] for day in daily.values()) for key in ("app", "focus", "rest")}
    active = [day for day in days if daily[day.isoformat()]["app"] > 0
              or daily[day.isoformat()]["focus"] > 0]
    streak = longest_streak = 0
    for day in days:
        values = daily[day.isoformat()]
        streak = streak + 1 if values["app"] or values["focus"] else 0
        longest_streak = max(longest_streak, streak)
    focus_segments = [row for row in segments if row["phase"] == "focus"]
    rest_segments = [row for row in segments if row["phase"] != "focus"]
    modern_focus = [row for row in focus_segments if not row["legacy"]]
    interruptions_by_day = {day.isoformat(): 0 for day in days}
    interruptions_by_reason = {"manual": 0, "app_inactive": 0}
    interruption_seconds = 0.0
    for row in interruption_rows:
        try:
            started = datetime.fromisoformat(row["started"])
            seconds = max(0, float(row.get("seconds", 0)))
        except (TypeError, ValueError):
            continue
        day = started.date().isoformat()
        if day not in interruptions_by_day:
            continue
        interruptions_by_day[day] += 1
        reason = row.get("reason")
        if reason in interruptions_by_reason:
            interruptions_by_reason[reason] += 1
        interruption_seconds += seconds
    interruption_count = len(interruption_rows)
    focus_hours = totals["focus"] / 3600
    return dict(start=start, end=end, days=days, daily=daily, totals=totals,
                apps=sorted(apps.items(), key=lambda pair: (-pair[1], pair[0])),
                app_days=app_days, hourly=hourly, weekday=weekday, segments=segments,
                active_days=len(active), longest_streak=longest_streak, streak=streak,
                completed_focus=completed_focus, completed_rest=completed_rest,
                focus_runs=len(modern_focus), rest_runs=len(rest_segments), buckets=buckets,
                longest_focus=max((row["seconds"] for row in modern_focus), default=0),
                average_focus=(sum(row["seconds"] for row in modern_focus) / len(modern_focus)
                               if modern_focus else 0),
                interruptions=interruption_rows, interruptions_by_day=interruptions_by_day,
                interruption_count=interruption_count,
                interruptions_by_reason=interruptions_by_reason,
                interruption_seconds=interruption_seconds,
                average_interruption=(interruption_seconds / interruption_count
                                      if interruption_count else 0),
                interruptions_per_focus_hour=(interruption_count / focus_hours
                                              if focus_hours else 0), since=since)
