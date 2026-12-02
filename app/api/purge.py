"""Scheduled cleanup: delete every site of every expired trial key, then mark the key purged.
It also clears the hashed IP of trial keys older than TRIAL_IP_HASH_DAYS, and of every
other kind of key (only the trial daily limit reads one), and deletes expired build tokens.

Run by `agentack purge-expired` (once, `--dry-run`, or `--loop` in the purger service).
Which keys qualify is decided from each key's current state (kind trial, expires_at passed,
not purged yet), and re-checked under the write lock for every site, so standard keys and
their sites are never touched. Each site is removed with the same code as
DELETE /v1/sites/{id}. A failure on one site is logged and the run moves on; that key is
not marked purged, so the next run tries again. Logs carry counts only.
"""

from __future__ import annotations

import logging
from contextlib import closing
from dataclasses import dataclass, field

from app.api.errors import ApiError
from app.api.service import SiteService
from app.storage import db

logger = logging.getLogger("agentack.purge")
MARKER_DAYS = 30
# The hashed IP stored with a trial key is only read by the per-IP daily limit (a 24-hour
# window in app.api.trial), so it is cleared once the key is older than this.
TRIAL_IP_HASH_DAYS = 2


@dataclass
class PlannedKey:
    key_id: int
    expires_at: str
    slugs: list[str]


@dataclass
class PurgeReport:
    keys_purged: int = 0
    sites_deleted: int = 0
    bytes_freed: int = 0
    failures: int = 0
    markers_pruned: int = 0
    # Renamed sites' old-name redirects whose 90-day hold ended (README "Renaming").
    redirects_pruned: int = 0
    ip_hashes_cleared: int = 0
    build_tokens_deleted: int = 0
    planned: list[PlannedKey] = field(default_factory=list)


def plan(service: SiteService) -> list[PlannedKey]:
    """What a purge would delete now, without deleting anything."""
    with closing(db.connect(service.layout.db_path)) as conn:
        keys = db.purgeable_trial_keys(conn, service.now())
        return [
            PlannedKey(int(key["id"]), key["expires_at"], [site["slug"] for site in db.list_sites(conn, int(key["id"]))])
            for key in keys
        ]


def purge_expired(service: SiteService, *, dry_run: bool = False) -> PurgeReport:
    report = PurgeReport()
    planned = plan(service)
    if dry_run:
        report.planned = planned
        return report
    for key in planned:
        with closing(db.connect(service.layout.db_path)) as conn:
            site_ids = [site["id"] for site in db.list_sites(conn, key.key_id)]
        failed = False
        for site_id in site_ids:
            try:
                report.bytes_freed += service.purge_site(key.key_id, site_id)
                report.sites_deleted += 1
            except ApiError as exc:
                if exc.status_code == 404:
                    # Kept (moved to a kept key) or deleted since the plan: nothing to do.
                    continue
                failed = True
                report.failures += 1
                logger.exception("purge: could not delete a site of trial key %d; will retry next run", key.key_id)
            except Exception:
                failed = True
                report.failures += 1
                logger.exception("purge: could not delete a site of trial key %d; will retry next run", key.key_id)
        if not failed:
            try:
                if service.mark_key_purged(key.key_id):
                    report.keys_purged += 1
            except Exception:
                report.failures += 1
                logger.exception("purge: could not mark trial key %d purged; will retry next run", key.key_id)
    # "This demo site has expired" is shown for 30 days, then the URL is a plain 404.
    try:
        report.markers_pruned = service.prune_expired_markers(MARKER_DAYS)
    except Exception:
        report.failures += 1
        logger.exception("purge: could not prune old expired-site markers")
    # The sites server already ignores an ended redirect; this only removes the file.
    try:
        report.redirects_pruned = service.prune_moved()
    except Exception:
        report.failures += 1
        logger.exception("purge: could not remove ended redirects of old site names")
    try:
        report.ip_hashes_cleared = service.clear_old_ip_hashes(TRIAL_IP_HASH_DAYS)
    except Exception:
        report.failures += 1
        logger.exception("purge: could not clear old IP hashes")
    try:
        report.build_tokens_deleted = service.delete_expired_build_tokens()
    except Exception:
        report.failures += 1
        logger.exception("purge: could not delete expired build tokens")
    counts = (
        report.keys_purged, report.sites_deleted, report.failures, report.markers_pruned,
        report.redirects_pruned, report.ip_hashes_cleared, report.build_tokens_deleted,
    )
    if any(counts):
        logger.info(
            "purge: %d trial keys purged, %d sites deleted, %d bytes freed, %d old markers removed,"
            " %d ended redirects removed, %d old IP hashes cleared, %d expired build tokens deleted,"
            " %d failures",
            report.keys_purged,
            report.sites_deleted,
            report.bytes_freed,
            report.markers_pruned,
            report.redirects_pruned,
            report.ip_hashes_cleared,
            report.build_tokens_deleted,
            report.failures,
        )
    return report
