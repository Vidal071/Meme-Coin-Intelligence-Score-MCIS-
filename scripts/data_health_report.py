"""Read-only health report for the research database.

The connection is set read-only before any query. The script only prints
aggregates. It does not print the database URL or other secrets.
"""

import json
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from meme_coin_intelligence.core.config import get_settings
from meme_coin_intelligence.db.session import create_db_engine
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

_WINDOW = timedelta(hours=24)
_STATUSES = ("started", "success", "partial_success", "failed", "skipped")
_CALLED_OUT_FLAGS = ("window_exceeds_pair_age", "primary_pair_changed")
_DECISION_CODES = frozenset({"primary_selected", "primary_not_selected", "primary_unresolved"})
_WINDOWS = ("5m", "1h", "6h", "24h")
_VERSIONS = frozenset({"v1", "v1_audit", "v2"})


@dataclass(frozen=True)
class StatusCount:
    status: str
    count: int
    avg_duration_seconds: Decimal | None
    max_duration_seconds: Decimal | None


@dataclass(frozen=True)
class ReasonCount:
    reason: str
    origin: str
    run_status: str
    occurrences: int


@dataclass(frozen=True)
class TableSize:
    name: str
    total_bytes: int


@dataclass(frozen=True)
class FlagCount:
    flag_code: str
    rule_version: str | None
    count: int


@dataclass(frozen=True)
class SamplingGap:
    previous_captured_at: datetime
    captured_at: datetime
    gap_seconds: Decimal
    interval_seconds: Decimal


@dataclass(frozen=True)
class PrimaryChange:
    chain: str
    token_address: str
    previous_pair_address: str | None
    pair_address: str | None
    captured_at: datetime


@dataclass(frozen=True)
class WindowAgeRatio:
    window: str
    flagged: int | None
    measured: int | None
    ratio: Decimal | None


@dataclass(frozen=True)
class HealthReport:
    as_of: datetime
    statuses: tuple[StatusCount, ...]
    overall_avg_duration_seconds: Decimal | None
    overall_max_duration_seconds: Decimal | None
    reasons: tuple[ReasonCount, ...]
    last_snapshot_at: datetime | None
    freshness_seconds: Decimal | None
    snapshots_per_hour: tuple[tuple[datetime, int], ...]
    new_tokens_per_hour: tuple[tuple[datetime, int], ...]
    observation_distribution: tuple[tuple[int, int], ...]
    gaps: tuple[SamplingGap, ...]
    primary_changes: tuple[PrimaryChange, ...]
    window_age_ratios: tuple[WindowAgeRatio, ...]
    unique_tokens: int
    observed_tokens: int
    tokens_in_multiple_runs: int
    primary_cross: tuple[tuple[str | None, bool | None, str, int], ...]
    flags: tuple[FlagCount, ...]
    unknown_dex_ids: tuple[tuple[str, int], ...]
    tables: tuple[TableSize, ...]
    raw_payloads_bytes: int | None
    growth_bytes_per_day: Decimal | None
    growth_span_seconds: Decimal | None


def main() -> None:
    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    try:
        with read_only_connection(engine) as connection:
            report = build_report(connection, datetime.now(UTC))
        print(render_report(report), end="")
    finally:
        engine.dispose()


@contextmanager
def read_only_connection(engine: Engine):
    # The Prisma transaction pooler may hand the backend to another client after
    # commit. A session-level read-only default would then block collector writes.
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        yield connection


def build_report(connection: Connection, as_of: datetime) -> HealthReport:
    start = as_of - _WINDOW
    statuses, overall_avg, overall_max = _run_statuses(connection, start, as_of)
    reasons = _reasons(connection, start, as_of)
    last_snapshot_at, freshness = _freshness(connection, as_of)
    hourly = _snapshots_per_hour(connection, as_of)
    unique_tokens, observed_tokens, repeated = _tokens(connection)
    return HealthReport(
        as_of=as_of,
        statuses=statuses,
        overall_avg_duration_seconds=overall_avg,
        overall_max_duration_seconds=overall_max,
        reasons=reasons,
        last_snapshot_at=last_snapshot_at,
        freshness_seconds=freshness,
        snapshots_per_hour=hourly,
        new_tokens_per_hour=_new_tokens_per_hour(connection, as_of),
        observation_distribution=_observation_distribution(connection),
        gaps=_sampling_gaps(connection),
        primary_changes=_primary_changes(connection),
        window_age_ratios=_window_age_ratios(connection),
        unique_tokens=unique_tokens,
        observed_tokens=observed_tokens,
        tokens_in_multiple_runs=repeated,
        primary_cross=_primary_cross(connection),
        flags=_flags(connection),
        unknown_dex_ids=_unknown_dex_ids(connection),
        tables=_table_sizes(connection),
        raw_payloads_bytes=_raw_payload_bytes(connection),
        growth_bytes_per_day=_growth_bytes_per_day(connection, as_of),
        growth_span_seconds=_growth_span_seconds(connection, as_of),
    )


def render_report(report: HealthReport) -> str:
    lines = [
        "Laporan kesehatan data",
        f"as_of: {_iso(report.as_of)}",
        "jendela run dan snapshot baru: 24 jam terakhir",
        "",
        "Run per status",
        _rows(
            ("status", "jumlah", "durasi_rata_rata_detik", "durasi_maksimum_detik"),
            [
                (
                    item.status,
                    item.count,
                    _number(item.avg_duration_seconds),
                    _number(item.max_duration_seconds),
                )
                for item in report.statuses
            ],
        ),
        (
            "durasi run yang berjalan: "
            f"rata-rata {_number(report.overall_avg_duration_seconds)} detik, "
            f"maksimum {_number(report.overall_max_duration_seconds)} detik"
        ),
        "",
        "Alasan failed dan skipped",
        _rows(
            ("alasan", "asal", "status_run", "kejadian"),
            [
                (item.reason, item.origin, item.run_status, item.occurrences)
                for item in report.reasons
            ],
        ),
        "",
        "Freshness",
        f"snapshot_terakhir: {_iso(report.last_snapshot_at)}",
        f"umur_detik: {_number(report.freshness_seconds)}",
        "",
        "Snapshot baru per jam",
        _rows(
            ("jam", "snapshot"),
            [(_iso(hour), count) for hour, count in report.snapshots_per_hour],
        ),
        "",
        "Token baru per jam",
        _rows(
            ("jam", "token_baru"),
            [(_iso(hour), count) for hour, count in report.new_tokens_per_hour],
        ),
        "",
        "Distribusi pengamatan token",
        _rows(
            ("kali_teramati", "jumlah_token"),
            report.observation_distribution,
        ),
        "",
        "Gap sampling",
        _rows(
            ("captured_at_sebelumnya", "captured_at", "selisih_detik", "interval_detik"),
            [
                (
                    _iso(item.previous_captured_at),
                    _iso(item.captured_at),
                    _number(item.gap_seconds),
                    _number(item.interval_seconds),
                )
                for item in report.gaps
            ],
        ),
        "",
        f"primary_pair_changed: {len(report.primary_changes)}",
        _rows(
            ("waktu", "chain", "token", "pair_lama", "pair_baru"),
            [
                (
                    _iso(item.captured_at),
                    item.chain,
                    item.token_address,
                    _missing(item.previous_pair_address),
                    _missing(item.pair_address),
                )
                for item in report.primary_changes
            ],
        ),
        "",
        "Rasio window_exceeds_pair_age",
        _rows(
            ("window", "flag", "terukur", "rasio"),
            [
                (item.window, _missing(item.flagged), _missing(item.measured), _number(item.ratio))
                for item in report.window_age_ratios
            ],
        ),
        "",
        "Token",
        f"token_unik: {report.unique_tokens}",
        f"token_teramati: {report.observed_tokens}",
        f"token_di_lebih_dari_satu_run: {report.tokens_in_multiple_runs}",
        "",
        "pair_type x liquidity_known x decision_reason",
        _rows(
            ("pair_type", "liquidity_known", "decision_reason", "jumlah"),
            [
                (_missing(pair_type), _missing(known), reason, count)
                for pair_type, known, reason, count in report.primary_cross
            ],
        ),
        "",
        "Flag",
        _rows(
            ("flag_code", "rule_version", "jumlah"),
            [
                (item.flag_code, _missing(item.rule_version), item.count)
                for item in report.flags
            ],
        ),
        "",
        "dex_id dengan pair_type unknown",
        _rows(("dex_id", "jumlah"), report.unknown_dex_ids),
        "",
        "Ukuran tabel",
        _rows(("tabel", "total_bytes"), [(item.name, item.total_bytes) for item in report.tables]),
        f"raw_payloads_total_bytes: {_missing(report.raw_payloads_bytes)}",
        f"rentang_pertumbuhan_detik: {_number(report.growth_span_seconds)}",
        f"estimasi_pertumbuhan_bytes_per_hari: {_number(report.growth_bytes_per_day)}",
        "",
    ]
    return "\n".join(lines)


def reason_events(status: str, error_summary: str | None) -> list[tuple[str, str, int]]:
    """Return (reason, origin, occurrences) from one error_summary."""
    if error_summary is None:
        return []
    try:
        payload = json.loads(error_summary)
    except json.JSONDecodeError:
        return [("unparseable_error_summary", "status", 1)]
    if not isinstance(payload, dict):
        return [("unparseable_error_summary", "status", 1)]
    notes = payload.get("notes")
    if isinstance(notes, list):
        events: list[tuple[str, str, int]] = []
        for note in notes:
            if not isinstance(note, dict):
                events.append(("unparseable_error_summary", "catatan", 1))
                continue
            reason = note.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                continue
            addresses = note.get("addresses")
            occurrences = len(addresses) if isinstance(addresses, list) and addresses else 1
            events.append((reason, "catatan", occurrences))
        return events
    reason = payload.get("reason")
    if isinstance(reason, str) and reason.strip() and status in {"failed", "skipped"}:
        return [(reason, "status", 1)]
    return []


def hour_buckets(
    as_of: datetime, counts: dict[datetime, int]
) -> tuple[tuple[datetime, int], ...]:
    start = as_of.astimezone(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
    buckets: list[tuple[datetime, int]] = []
    for offset in range(24):
        hour = start + timedelta(hours=offset)
        buckets.append((hour, counts.get(hour, 0)))
    return tuple(buckets)


def growth_per_day(total_bytes: int, earliest: datetime | None, as_of: datetime) -> Decimal | None:
    if earliest is None:
        return None
    elapsed = Decimal(str((as_of - earliest).total_seconds()))
    if elapsed <= 0:
        return None
    return Decimal(total_bytes) * Decimal(86400) / elapsed


def _run_statuses(
    connection: Connection, start: datetime, as_of: datetime
) -> tuple[tuple[StatusCount, ...], Decimal | None, Decimal | None]:
    rows = connection.execute(
        text(
            """
            SELECT status,
                   count(*)::int AS runs,
                   avg(EXTRACT(EPOCH FROM (finished_at - started_at)))
                       FILTER (WHERE finished_at IS NOT NULL) AS avg_seconds,
                   max(EXTRACT(EPOCH FROM (finished_at - started_at)))
                       FILTER (WHERE finished_at IS NOT NULL) AS max_seconds
            FROM collection_runs
            WHERE started_at >= :start AND started_at <= :as_of
            GROUP BY status
            """
        ),
        {"start": start, "as_of": as_of},
    ).all()
    found = {row.status: row for row in rows}
    statuses = tuple(
        StatusCount(
            status=status,
            count=found[status].runs if status in found else 0,
            avg_duration_seconds=_decimal(found[status].avg_seconds) if status in found else None,
            max_duration_seconds=_decimal(found[status].max_seconds) if status in found else None,
        )
        for status in _STATUSES
    )
    overall = connection.execute(
        text(
            """
            SELECT avg(EXTRACT(EPOCH FROM (finished_at - started_at))) AS avg_seconds,
                   max(EXTRACT(EPOCH FROM (finished_at - started_at))) AS max_seconds
            FROM collection_runs
            WHERE started_at >= :start
              AND started_at <= :as_of
              AND finished_at IS NOT NULL
              AND status <> 'skipped'
            """
        ),
        {"start": start, "as_of": as_of},
    ).one()
    return statuses, _decimal(overall.avg_seconds), _decimal(overall.max_seconds)


def _reasons(connection: Connection, start: datetime, as_of: datetime) -> tuple[ReasonCount, ...]:
    rows = connection.execute(
        text(
            """
            SELECT status, error_summary
            FROM collection_runs
            WHERE started_at >= :start AND started_at <= :as_of
            """
        ),
        {"start": start, "as_of": as_of},
    ).all()
    counts: Counter[tuple[str, str, str]] = Counter()
    for row in rows:
        for reason, origin, occurrences in reason_events(row.status, row.error_summary):
            counts[(reason, origin, row.status)] += occurrences
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(
        ReasonCount(reason, origin, run_status, occurrences)
        for (reason, origin, run_status), occurrences in ordered
    )


def _freshness(
    connection: Connection, as_of: datetime
) -> tuple[datetime | None, Decimal | None]:
    last_snapshot_at = connection.execute(
        text("SELECT max(captured_at) FROM token_snapshots")
    ).scalar_one()
    if last_snapshot_at is None:
        return None, None
    return last_snapshot_at, Decimal(str((as_of - last_snapshot_at).total_seconds()))


def _snapshots_per_hour(
    connection: Connection, as_of: datetime
) -> tuple[tuple[datetime, int], ...]:
    hour_start = as_of.astimezone(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=23
    )
    hour_end = hour_start + timedelta(hours=24)
    rows = connection.execute(
        text(
            """
            SELECT date_trunc('hour', captured_at) AS hour, count(*)::int AS snapshots
            FROM token_snapshots
            WHERE captured_at >= :hour_start AND captured_at < :hour_end
            GROUP BY date_trunc('hour', captured_at)
            """
        ),
        {"hour_start": hour_start, "hour_end": hour_end},
    ).all()
    counts = {_utc_hour(row.hour): row.snapshots for row in rows}
    return hour_buckets(as_of, counts)


def _tokens(connection: Connection) -> tuple[int, int, int]:
    unique_tokens = connection.execute(text("SELECT count(*)::int FROM tokens")).scalar_one()
    observed = connection.execute(
        text("SELECT count(DISTINCT token_id)::int FROM token_snapshots")
    ).scalar_one()
    repeated = connection.execute(
        text(
            """
            SELECT count(*)::int
            FROM (
                SELECT token_id
                FROM token_snapshots
                GROUP BY token_id
                HAVING count(DISTINCT collection_id) > 1
            ) AS repeated
            """
        )
    ).scalar_one()
    return unique_tokens, observed, repeated


def _primary_cross(
    connection: Connection,
) -> tuple[tuple[str | None, bool | None, str, int], ...]:
    rows = connection.execute(
        text(
            """
            SELECT pairs.pair_type,
                   token_primary_pairs.liquidity_known,
                   token_primary_pairs.decision_reason,
                   count(*)::int AS decisions
            FROM token_primary_pairs
            LEFT JOIN pairs ON pairs.id = token_primary_pairs.pair_id
            GROUP BY pairs.pair_type,
                     token_primary_pairs.liquidity_known,
                     token_primary_pairs.decision_reason
            ORDER BY count(*) DESC, pairs.pair_type, token_primary_pairs.decision_reason
            """
        )
    ).all()
    return tuple(
        (row.pair_type, row.liquidity_known, row.decision_reason, row.decisions) for row in rows
    )


def decision_version(flag_code: str, field: str, details: dict | None) -> str | None:
    """Separate active v2 flags from v1 audit flags without rewriting old rows."""
    document = details or {}
    labeled = document.get("rule_version")
    if isinstance(labeled, str) and labeled in _VERSIONS:
        return labeled
    if field == "primary_pair_v1":
        return "v1_audit"
    if flag_code not in _DECISION_CODES:
        return None
    if document.get("rule") == "base_liquidity_v1":
        return "v1"
    return "v2"


def _flags(connection: Connection) -> tuple[FlagCount, ...]:
    rows = connection.execute(
        text("SELECT flag_code, field, details FROM data_quality_flags")
    ).all()
    counts: Counter[tuple[str, str | None]] = Counter()
    for row in rows:
        version = decision_version(row.flag_code, row.field, row.details)
        counts[(row.flag_code, version)] += 1
    for code in _CALLED_OUT_FLAGS:
        if not any(flag_code == code for flag_code, _version in counts):
            counts[(code, None)] = 0
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0][0], item[0][1] or ""))
    return tuple(
        FlagCount(flag_code, version, count) for (flag_code, version), count in ordered
    )


def _new_tokens_per_hour(
    connection: Connection, as_of: datetime
) -> tuple[tuple[datetime, int], ...]:
    hour_start = as_of.astimezone(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=23
    )
    hour_end = hour_start + timedelta(hours=24)
    rows = connection.execute(
        text(
            """
            SELECT date_trunc('hour', first_seen) AS hour, count(*)::int AS tokens
            FROM (
                SELECT min(captured_at) AS first_seen
                FROM token_snapshots
                GROUP BY token_id
            ) AS firsts
            WHERE first_seen >= :hour_start AND first_seen < :hour_end
            GROUP BY date_trunc('hour', first_seen)
            """
        ),
        {"hour_start": hour_start, "hour_end": hour_end},
    ).all()
    counts = {_utc_hour(row.hour): row.tokens for row in rows}
    return hour_buckets(as_of, counts)


def _observation_distribution(connection: Connection) -> tuple[tuple[int, int], ...]:
    rows = connection.execute(
        text(
            """
            SELECT observations, count(*)::int AS tokens
            FROM (
                SELECT count(DISTINCT collection_id) AS observations
                FROM token_snapshots
                GROUP BY token_id
            ) AS counts
            GROUP BY observations
            ORDER BY observations
            """
        )
    ).all()
    return tuple((int(row.observations), row.tokens) for row in rows)


def _sampling_gaps(connection: Connection) -> tuple[SamplingGap, ...]:
    rows = connection.execute(
        text(
            """
            WITH captures AS (
                SELECT collection_id, min(captured_at) AS captured_at
                FROM token_snapshots
                GROUP BY collection_id
            ),
            ordered AS (
                SELECT captures.captured_at,
                       lag(captures.captured_at) OVER (
                           ORDER BY captures.captured_at, captures.collection_id
                       ) AS previous_captured_at,
                       lag(collection_runs.collector_interval_seconds) OVER (
                           ORDER BY captures.captured_at, captures.collection_id
                       ) AS previous_interval,
                       collection_runs.collector_interval_seconds AS interval_seconds
                FROM captures
                JOIN collection_runs
                  ON collection_runs.collection_id = captures.collection_id
            )
            SELECT previous_captured_at,
                   captured_at,
                   EXTRACT(EPOCH FROM (captured_at - previous_captured_at)) AS gap_seconds,
                   COALESCE(previous_interval, interval_seconds) AS interval_seconds
            FROM ordered
            WHERE previous_captured_at IS NOT NULL
              AND COALESCE(previous_interval, interval_seconds) IS NOT NULL
              AND EXTRACT(EPOCH FROM (captured_at - previous_captured_at))
                  > 2 * COALESCE(previous_interval, interval_seconds)
            ORDER BY captured_at
            """
        )
    ).all()
    gaps: list[SamplingGap] = []
    for row in rows:
        gap_seconds = _decimal(row.gap_seconds)
        interval_seconds = _decimal(row.interval_seconds)
        if gap_seconds is None or interval_seconds is None:
            continue
        gaps.append(
            SamplingGap(
                row.previous_captured_at,
                row.captured_at,
                gap_seconds,
                interval_seconds,
            )
        )
    return tuple(gaps)


def _primary_changes(connection: Connection) -> tuple[PrimaryChange, ...]:
    rows = connection.execute(
        text(
            """
            SELECT tokens.chain,
                   tokens.address,
                   data_quality_flags.details->>'previous_pair_address' AS previous_pair,
                   data_quality_flags.details->>'pair_address' AS pair_address,
                   token_snapshots.captured_at
            FROM data_quality_flags
            JOIN token_snapshots ON token_snapshots.id = data_quality_flags.snapshot_id
            JOIN tokens ON tokens.id = token_snapshots.token_id
            WHERE data_quality_flags.flag_code = 'primary_pair_changed'
            ORDER BY token_snapshots.captured_at, tokens.chain, tokens.address
            """
        )
    ).all()
    return tuple(
        PrimaryChange(
            row.chain,
            row.address,
            row.previous_pair,
            row.pair_address,
            row.captured_at,
        )
        for row in rows
    )


def _window_age_ratios(connection: Connection) -> tuple[WindowAgeRatio, ...]:
    rows = connection.execute(
        text(
            """
            SELECT snapshot_metrics."window" AS window_name,
                   count(data_quality_flags.id)::int AS flagged,
                   count(*)::int AS measured
            FROM snapshot_metrics
            LEFT JOIN data_quality_flags
              ON data_quality_flags.snapshot_id = snapshot_metrics.snapshot_id
             AND data_quality_flags.flag_code = 'window_exceeds_pair_age'
             AND data_quality_flags.field = snapshot_metrics."window"
            GROUP BY snapshot_metrics."window"
            """
        )
    ).all()
    found = {row.window_name: row for row in rows}
    ratios: list[WindowAgeRatio] = []
    for window in _WINDOWS:
        row = found.get(window)
        if row is None or row.measured == 0:
            ratios.append(WindowAgeRatio(window, None, None, None))
            continue
        ratios.append(
            WindowAgeRatio(
                window,
                row.flagged,
                row.measured,
                Decimal(row.flagged) / Decimal(row.measured),
            )
        )
    return tuple(ratios)


def _unknown_dex_ids(connection: Connection) -> tuple[tuple[str, int], ...]:
    rows = connection.execute(
        text(
            """
            SELECT dex_id, count(*)::int AS pairs
            FROM pairs
            WHERE pair_type = 'unknown'
            GROUP BY dex_id
            ORDER BY count(*) DESC, dex_id
            """
        )
    ).all()
    return tuple((row.dex_id, row.pairs) for row in rows)


def _table_sizes(connection: Connection) -> tuple[TableSize, ...]:
    rows = connection.execute(
        text(
            """
            SELECT c.relname AS name, pg_total_relation_size(c.oid)::bigint AS total_bytes
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r'
            ORDER BY pg_total_relation_size(c.oid) DESC, c.relname
            """
        )
    ).all()
    return tuple(TableSize(row.name, int(row.total_bytes)) for row in rows)


def _raw_payload_bytes(connection: Connection) -> int | None:
    size = connection.execute(
        text("SELECT pg_total_relation_size('raw_payloads')::bigint")
    ).scalar_one_or_none()
    if size is None:
        return None
    return int(size)


def _growth_span_seconds(connection: Connection, as_of: datetime) -> Decimal | None:
    earliest = connection.execute(text("SELECT min(fetched_at) FROM raw_payloads")).scalar_one()
    if earliest is None:
        return None
    elapsed = Decimal(str((as_of - earliest).total_seconds()))
    if elapsed <= 0:
        return None
    return elapsed


def _growth_bytes_per_day(connection: Connection, as_of: datetime) -> Decimal | None:
    total = connection.execute(
        text(
            """
            SELECT coalesce(sum(pg_total_relation_size(c.oid)), 0)::bigint
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r'
            """
        )
    ).scalar_one()
    earliest = connection.execute(text("SELECT min(fetched_at) FROM raw_payloads")).scalar_one()
    return growth_per_day(int(total), earliest, as_of)


def _utc_hour(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _number(value: Decimal | None) -> str:
    if value is None:
        return "NULL"
    return format(value.normalize(), "f")


def _missing(value: object) -> str:
    if value is None:
        return "NULL"
    return str(value)


def _iso(value: datetime | None) -> str:
    if value is None:
        return "NULL"
    return value.astimezone(UTC).isoformat()


def _rows(headers: tuple[str, ...], rows: list[tuple[object, ...]] | tuple) -> str:
    rendered = [headers, *rows]
    widths = [
        max(len(str(row[index])) for row in rendered) for index in range(len(headers))
    ]
    lines = []
    for row in rendered:
        lines.append("  ".join(str(value).ljust(widths[index]) for index, value in enumerate(row)))
    if len(rendered) == 1:
        lines.append("(kosong)")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
