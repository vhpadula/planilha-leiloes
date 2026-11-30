"""One run of the pipeline for the desktop app (no Tk here, so it can be tested).

The input spreadsheet is never modified: it is copied into the chosen output
folder and the copy is filled. Every run starts from a fresh job database, and
only links whose column has no bairro yet are processed (bairro is always
written by the pipeline, so a filled bairro means "already done").
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from config.settings import Settings
from core.complement import Complementer
from core.extractor import Extractor
from core.orchestrator import Orchestrator, Progress, ProgressCallback
from core.scraper import Scraper
from core.writer import Writer
from db.state import JobStore

logger = logging.getLogger(__name__)

APP_NAME = "PlanilhaLeiloes"


def app_dir() -> Path:
    """Per-user folder for the app's settings, Chrome profile, logs and run databases."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- Friendly (Portuguese) wording ----

def descrever(status: str, erro: str | None) -> str:
    """Job status + technical error -> short sentence a non-technical user understands."""
    e = (erro or "").lower()
    if status == "gravado":
        return "Preenchido"
    if status == "removido":
        return "Leilão encerrado ou retirado do site"
    if "authentication" in e or "api key" in e or "401" in e:
        return "Chave da API inválida"
    if "credit" in e or "billing" in e:
        return "Sem créditos na conta da API"
    if "cloudflare" in e or "blocked" in e or "captcha" in e:
        return "O site bloqueou o acesso automático — preencher à mão"
    if "scrape failed" in e or "timeout" in e:
        return "O site não respondeu — tentar de novo mais tarde"
    if "no property data" in e:
        return "Página sem dados do imóvel"
    if "extraction failed" in e or "validation" in e:
        return "Não foi possível ler os dados — conferir à mão"
    return "Erro inesperado — ver o arquivo de registro"


SITUACAO_OK = {"gravado"}


@dataclass
class Resultado:
    saida: Path
    total: int = 0
    preenchidos: int = 0
    removidos: int = 0
    revisar: list[tuple[str, str]] = field(default_factory=list)  # (link, motivo)
    ja_preenchidos: int = 0
    cancelado: bool = False


def nome_saida(entrada: Path, pasta: Path, agora: datetime | None = None) -> Path:
    """'Leilões.xlsx' -> '<pasta>/Leilões - preenchida 25-11-2026 14h30.xlsx' (never overwrites)."""
    agora = agora or datetime.now()
    base = f"{entrada.stem} - preenchida {agora:%d-%m-%Y %Hh%M}"
    alvo = pasta / f"{base}.xlsx"
    n = 2
    while alvo.exists():
        alvo = pasta / f"{base} ({n}).xlsx"
        n += 1
    return alvo


def contar_links(planilha: Path) -> tuple[int, int]:
    """(links to process, links already filled) — for the screen before running."""
    import openpyxl

    from config.settings import FIRST_DATA_COL, ROW_MAP

    wb = openpyxl.load_workbook(planilha)
    novos = feitos = 0
    try:
        for aba, cfg in ROW_MAP.items():
            if aba not in wb.sheetnames:
                continue
            ws = wb[aba]
            col = FIRST_DATA_COL
            while ws.cell(row=cfg["fields"]["endereco"], column=col).value is not None:
                cell = ws.cell(row=cfg["fields"]["endereco"], column=col)
                if cell.hyperlink and cell.hyperlink.target:
                    if ws.cell(row=cfg["fields"]["bairro"], column=col).value in (None, ""):
                        novos += 1
                    else:
                        feitos += 1
                col += 1
    finally:
        wb.close()
    return novos, feitos


def chrome_instalado() -> bool:
    if sys.platform != "win32":
        return True  # dev machines: let Playwright report it
    candidatos = [
        os.environ.get("PROGRAMFILES", r"C:\Program Files"),
        os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    return any(
        Path(b, "Google", "Chrome", "Application", "chrome.exe").exists() for b in candidatos if b
    )


def verificar_chave(api_key: str) -> str | None:
    """None when the key works, else a message in Portuguese. Free call (lists models)."""
    import anthropic

    try:
        anthropic.Anthropic(api_key=api_key, max_retries=1, timeout=20).models.list(limit=1)
        return None
    except anthropic.AuthenticationError:
        return "Chave inválida. Confira se copiou a chave inteira (começa com sk-ant-)."
    except anthropic.PermissionDeniedError:
        return "Esta chave não tem permissão para usar a API."
    except anthropic.APIConnectionError:
        return "Sem conexão com a internet (ou a Anthropic está fora do ar)."
    except anthropic.APIError as exc:
        return f"Não foi possível validar a chave: {exc}"


async def processar(
    entrada: Path,
    pasta_saida: Path,
    api_key: str,
    on_progress: ProgressCallback | None = None,
    on_etapa=None,
) -> Resultado:
    """Copy the sheet to the output folder and fill the copy. Cancel the task to stop."""
    etapa = on_etapa or (lambda _msg: None)
    pasta_saida.mkdir(parents=True, exist_ok=True)
    saida = nome_saida(entrada, pasta_saida)
    shutil.copy2(entrada, saida)
    resultado = Resultado(saida=saida)

    base = app_dir()
    runs = base / "execucoes"
    runs.mkdir(exist_ok=True)
    settings = Settings(
        anthropic_api_key=api_key,
        planilha_path=saida,
        log_level="INFO",
        db_path=runs / f"{datetime.now():%Y%m%d_%H%M%S}.db",
        browser_profile_dir=base / "chrome",
    )

    store = JobStore(settings.db_path)
    orch = Orchestrator(
        settings, store, Scraper(settings), Extractor(settings),
        Complementer(settings), Writer(settings), on_progress=on_progress,
    )
    await store.init()
    report = await orch.build_queue_from_spreadsheet(only_unfilled=True)
    resultado.total = report.added
    _, resultado.ja_preenchidos = contar_links(entrada)
    if report.added == 0:
        await store.close()
        return resultado

    etapa("Abrindo o Chrome…")
    try:
        # sync mode: per-leilão progress; the Batch API can take hours with no feedback
        await orch.run(batch=False, backup=False)
    except asyncio.CancelledError:
        resultado.cancelado = True

    # orch.run closes the store; reopen it read-only-ish to build the summary
    store = JobStore(settings.db_path)
    await store.init()
    try:
        for job in await store.all_jobs():
            if job.status == "gravado":
                resultado.preenchidos += 1
            elif job.status == "removido":
                resultado.removidos += 1
            elif job.status in ("revisão", "erro"):
                resultado.revisar.append((job.url, descrever(job.status, job.erro)))
    finally:
        await store.close()
    return resultado
