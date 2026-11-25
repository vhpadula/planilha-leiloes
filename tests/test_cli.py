"""Tests for main.py — all collaborators mocked, no browser/API/DB/xlsx."""
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from config.settings import ConfigError, Settings
from core.orchestrator import RunReport
from db.state import EnqueueReport, Job


# ---- Shared fixtures ----

@pytest.fixture
def fake_settings():
    return Settings(
        anthropic_api_key="sk-ant-fake",
        planilha_path=Path("./fake.xlsx"),
        log_level="WARNING",
        db_path=Path(":memory:"),
        browser_profile_dir=Path("./profile"),
    )


@pytest.fixture
def fake_job():
    return Job(
        id=1,
        url="https://example.com",
        aba="Judiciais",
        col_idx=4,
        status="gravado",
        tentativas=1,
        json_result='{"tipo":"judicial"}',
        erro=None,
        created_at=datetime.now(),
        updated_at=datetime.now(),
    )


_DEFAULT_SUMMARY = {"pendente": 2, "gravado": 1}


def _make_store_and_orch(fake_job=None, summary=None):
    mock_store = MagicMock()
    mock_store.init = AsyncMock()
    mock_store.close = AsyncMock()
    mock_store.summary = AsyncMock(
        return_value=_DEFAULT_SUMMARY if summary is None else summary
    )

    mock_orch = MagicMock()
    mock_orch.build_queue_from_file = AsyncMock(return_value=EnqueueReport(added=3, skipped=1))
    mock_orch.run = AsyncMock(return_value=RunReport(gravado=2, revisao=0, erro=1, total=3))
    if fake_job is not None:
        mock_orch.run_single = AsyncMock(return_value=fake_job)

    return mock_store, mock_orch


# ---- Parser tests ----

class TestBuildParser:
    def setup_method(self):
        from main import build_parser
        self.parser = build_parser()

    def test_queue_links(self):
        args = self.parser.parse_args(["queue", "--links", "links.txt"])
        assert args.command == "queue"
        assert args.links == "links.txt"

    def test_run_batch(self):
        args = self.parser.parse_args(["run", "--batch"])
        assert args.command == "run"
        assert args.batch is True
        assert args.url is None

    def test_run_url(self):
        args = self.parser.parse_args(["run", "--url", "https://leilao.com/123"])
        assert args.command == "run"
        assert args.batch is False
        assert args.url == "https://leilao.com/123"

    def test_status(self):
        args = self.parser.parse_args(["status"])
        assert args.command == "status"

    def test_unknown_command_exits_2(self):
        with pytest.raises(SystemExit) as exc:
            self.parser.parse_args(["unknown"])
        assert exc.value.code == 2

    def test_no_subcommand_exits_2(self):
        with pytest.raises(SystemExit) as exc:
            self.parser.parse_args([])
        assert exc.value.code == 2

    def test_run_no_mode_exits_2(self):
        with pytest.raises(SystemExit) as exc:
            self.parser.parse_args(["run"])
        assert exc.value.code == 2

    def test_run_both_modes_exits_2(self):
        with pytest.raises(SystemExit) as exc:
            self.parser.parse_args(["run", "--batch", "--url", "https://x.com"])
        assert exc.value.code == 2

    def test_queue_without_links_reads_spreadsheet(self):
        # --links is optional since 40203f2: without it, links come from PLANILHA_PATH.
        args = self.parser.parse_args(["queue"])
        assert args.command == "queue"
        assert args.links is None


# ---- main() integration tests (mocked collaborators) ----

class TestMain:
    def _run(self, argv, fake_settings, mock_store, mock_orch):
        import main as m
        with (
            patch.object(m, "load_settings", return_value=fake_settings),
            patch.object(m, "_wire_deps", return_value=(mock_store, mock_orch)),
        ):
            return m.main(argv)

    def test_config_error_exits_2_before_wiring(self, fake_settings, capsys):
        import main as m
        wire_spy = MagicMock()
        with (
            patch.object(m, "load_settings", side_effect=ConfigError("Missing ANTHROPIC_API_KEY")),
            patch.object(m, "_wire_deps", wire_spy),
        ):
            code = m.main(["status"])
        assert code == 2
        assert "ANTHROPIC_API_KEY" in capsys.readouterr().err
        wire_spy.assert_not_called()

    def test_status_prints_summary(self, fake_settings, capsys):
        mock_store, mock_orch = _make_store_and_orch(summary={"gravado": 5, "pendente": 2})
        code = self._run(["status"], fake_settings, mock_store, mock_orch)
        assert code == 0
        out = capsys.readouterr().out
        assert "gravado" in out
        assert "5" in out
        assert "pendente" in out
        assert "2" in out

    def test_status_empty_queue(self, fake_settings, capsys):
        mock_store, mock_orch = _make_store_and_orch(summary={})
        code = self._run(["status"], fake_settings, mock_store, mock_orch)
        assert code == 0
        assert "empty" in capsys.readouterr().out.lower()

    def test_queue_adds_links(self, fake_settings, tmp_path, capsys):
        links_file = tmp_path / "links.txt"
        links_file.write_text("https://a.com\nhttps://b.com\n")
        mock_store, mock_orch = _make_store_and_orch()
        code = self._run(["queue", "--links", str(links_file)], fake_settings, mock_store, mock_orch)
        assert code == 0
        out = capsys.readouterr().out
        assert "3" in out  # added
        assert "1" in out  # skipped
        mock_orch.build_queue_from_file.assert_awaited_once()

    def test_queue_missing_file_exits_1(self, fake_settings, capsys):
        mock_store, mock_orch = _make_store_and_orch()
        code = self._run(["queue", "--links", "/nonexistent/links.txt"], fake_settings, mock_store, mock_orch)
        assert code == 1
        assert "not found" in capsys.readouterr().err.lower()

    def test_run_batch_prints_summary(self, fake_settings, capsys):
        mock_store, mock_orch = _make_store_and_orch()
        code = self._run(["run", "--batch"], fake_settings, mock_store, mock_orch)
        assert code == 0
        out = capsys.readouterr().out
        assert "gravado" in out
        assert "2" in out
        mock_orch.run.assert_awaited_once_with(batch=True)

    def test_run_batch_exits_0_even_with_errors(self, fake_settings, capsys):
        mock_store, mock_orch = _make_store_and_orch()
        mock_orch.run = AsyncMock(return_value=RunReport(gravado=0, revisao=1, erro=3, total=4))
        code = self._run(["run", "--batch"], fake_settings, mock_store, mock_orch)
        assert code == 0

    def test_run_url_prints_job_status(self, fake_settings, fake_job, capsys):
        mock_store, mock_orch = _make_store_and_orch(fake_job=fake_job)
        code = self._run(["run", "--url", "https://example.com"], fake_settings, mock_store, mock_orch)
        assert code == 0
        out = capsys.readouterr().out
        assert "gravado" in out
        mock_orch.run_single.assert_awaited_once_with("https://example.com")

    def test_run_url_prints_json_result(self, fake_settings, fake_job, capsys):
        mock_store, mock_orch = _make_store_and_orch(fake_job=fake_job)
        self._run(["run", "--url", "https://example.com"], fake_settings, mock_store, mock_orch)
        assert "judicial" in capsys.readouterr().out

    def test_run_url_with_error_prints_to_stderr(self, fake_settings, capsys):
        err_job = Job(
            id=2,
            url="https://fail.com",
            aba=None,
            col_idx=None,
            status="erro",
            tentativas=1,
            json_result=None,
            erro="Write failed",
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        mock_store, mock_orch = _make_store_and_orch(fake_job=err_job)
        code = self._run(["run", "--url", "https://fail.com"], fake_settings, mock_store, mock_orch)
        assert code == 0
        assert "Write failed" in capsys.readouterr().err

    def test_store_always_closed(self, fake_settings, capsys):
        mock_store, mock_orch = _make_store_and_orch(summary={})
        self._run(["status"], fake_settings, mock_store, mock_orch)
        mock_store.close.assert_awaited_once()
