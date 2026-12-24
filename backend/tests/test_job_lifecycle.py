"""Closing jobs that disappeared, partial scrapes, and validation of new company sources."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from backend.database import JobDatabase
from backend.scheduler import ScrapingScheduler
from backend.scrapers.greenhouse import GreenhouseScraper
from backend.scrapers.scraper_manager import ScraperManager, validate_company_source


def job(job_id, company="Acme", platform="greenhouse"):
    return {"id": job_id, "title": "Engineer", "company": company, "platform": platform,
            "location": "London, UK", "url": f"https://example.com/{job_id}"}


class ExpiryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.db = JobDatabase(db_path=os.path.join(self.tmp.name, "jobs.db"))

    def active(self):
        return {j["id"] for j in self.db.get_jobs()}

    def test_only_unseen_jobs_of_fully_read_boards_are_closed(self):
        self.db.save_or_update_jobs([job("a1"), job("a2"), job("b1", "Beta"), job("l1", platform="lever")])
        self.assertEqual(self.db.expire_missing_jobs("greenhouse", ["Acme"], ["a1"]), 1)
        self.assertEqual(self.active(), {"a1", "b1", "l1"})

    def test_reappearing_job_is_reopened(self):
        self.db.save_or_update_jobs([job("a1")])
        self.db.expire_missing_jobs("greenhouse", ["Acme"], [])
        self.assertEqual(self.active(), set())
        self.db.save_or_update_jobs([job("a1")])
        self.assertEqual(self.active(), {"a1"})

    def test_jobs_not_confirmed_for_two_weeks_are_closed(self):
        self.db.save_or_update_jobs([job("old"), job("new")])
        old = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
        with self.db._get_connection() as conn:
            conn.execute("UPDATE jobs SET last_checked = ? WHERE id = 'old'", (old,))
        self.assertEqual(self.db.expire_stale_jobs(), 1)
        self.assertEqual(self.active(), {"new"})

    def test_run_records_counts_per_platform_and_closes_missing_jobs(self):
        self.db.save_or_update_jobs([job("gone")])
        manager = mock.Mock()
        manager.scrape_all.return_value = {"jobs": [job("a1"), job("l1", platform="lever")], "platforms": {
            "greenhouse": {"jobs": [job("a1")], "jobs_count": 1, "status": "success", "complete_companies": ["Acme"]},
            "lever": {"jobs": [job("l1", platform="lever")], "jobs_count": 1, "status": "partial", "complete_companies": []}}}
        result = ScrapingScheduler(manager, self.db).run_now()
        self.assertEqual((result["new_jobs"], result["expired_jobs"]), (2, 1))
        with self.db._get_connection() as conn:
            rows = conn.execute("SELECT platform, new_jobs FROM scraper_runs ORDER BY platform").fetchall()
        self.assertEqual([(r["platform"], r["new_jobs"]) for r in rows], [("greenhouse", 1), ("lever", 1)])


class PartialScrapeTests(unittest.TestCase):
    def test_failed_board_is_reported_and_not_treated_as_empty(self):
        manager = ScraperManager()
        manager.platforms_config = {"greenhouse": {"companies": [{"token": "ok", "name": "Ok"}, {"token": "bad", "name": "Bad"}]}}
        scraper = GreenhouseScraper(delay_between_requests=0)
        good = mock.Mock()
        good.json.return_value = {"jobs": []}
        manager.scrapers["greenhouse"] = scraper
        with mock.patch.object(scraper, "get", side_effect=lambda url, **_: good if "/ok/" in url else None):
            result = manager.scrape_platform("greenhouse")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["complete_companies"], ["Ok"])
        self.assertIn("Bad", result["error"])


class UkOnlyScrapeTests(unittest.TestCase):
    def test_full_scrape_drops_non_uk_jobs_and_keeps_uk_ones(self):
        scraper = GreenhouseScraper(delay_between_requests=0)
        response = mock.Mock()
        response.json.return_value = {"jobs": [
            {"id": i, "title": "Engineer", "location": {"name": place}, "content": "Python"}
            for i, place in enumerate(("London, UK", "Paris, France", "New York; London, UK"))]}
        board = {"token": "acme", "name": "Acme"}
        with mock.patch.object(scraper, "get", return_value=response):
            self.assertEqual([j["source_job_id"] for j in scraper.scrape_all([board])], ["0", "2"])
            self.assertEqual(len(scraper.scrape_company(board)), 3)  # parsing a board directly is unchanged


class CompanySourceTests(unittest.TestCase):
    def test_hosts_outside_the_platform_are_refused(self):
        for host in ("127.0.0.1:9999", "localhost", "169.254.169.254", "evil.com/x.myworkdayjobs.com",
                     "a.myworkdayjobs.com.evil.com", "user@a.myworkdayjobs.com", "a.myworkdayjobs.com\n"):
            clean = host.strip() == "a.myworkdayjobs.com"  # surrounding whitespace is trimmed, not dangerous
            with self.subTest(host=host):
                if clean:
                    self.assertEqual(validate_company_source("workday", {"token": "a", "name": "A", "host": host})["host"], host.strip())
                else:
                    with self.assertRaises(ValueError):
                        validate_company_source("workday", {"token": "a", "name": "A", "host": host})

    def test_token_cannot_change_the_request_host(self):
        for token in ("evil.com/x", "a.b", "../x", "a@b", ""):
            with self.subTest(token=token), self.assertRaises(ValueError):
                validate_company_source("breezyhr", {"token": token, "name": "A"})

    def test_entries_use_the_keys_each_scraper_reads(self):
        self.assertEqual(
            validate_company_source("workday", {"token": "nvidia", "name": "NVIDIA", "host": "nvidia.wd5.myworkdayjobs.com", "site": "Ext"}),
            {"tenant": "nvidia", "name": "NVIDIA", "host": "nvidia.wd5.myworkdayjobs.com", "site": "Ext"})
        self.assertEqual(
            validate_company_source("oracle_cloud", {"token": "o", "name": "O", "host": "eeho.fa.us2.oraclecloud.com", "site": "CX_1"}),
            {"token": "o", "name": "O", "host": "eeho.fa.us2.oraclecloud.com", "site_id": "CX_1"})


if __name__ == "__main__":
    unittest.main()
