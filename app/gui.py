"""Janela do aplicativo: escolher a planilha, a pasta de saída e clicar em Iniciar."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from app.runner import (
    Resultado,
    app_dir,
    chrome_instalado,
    contar_links,
    descrever,
    processar,
    verificar_chave,
)
from app._version import VERSAO
from core.orchestrator import Progress

TITULO = "Preencher Planilha de Leilões"
log = logging.getLogger("app")


# ---- Configuração salva no computador ----

def _config_path() -> Path:
    return app_dir() / "config.json"


def carregar_config() -> dict:
    try:
        return json.loads(_config_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def salvar_config(cfg: dict) -> None:
    _config_path().write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def configurar_registro() -> Path:
    pasta = app_dir() / "registros"
    pasta.mkdir(exist_ok=True)
    arquivo = pasta / f"{datetime.now():%Y-%m-%d_%Hh%M}.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.FileHandler(arquivo, encoding="utf-8")],
        force=True,
    )
    return arquivo


def abrir(caminho: Path) -> None:
    """Abre um arquivo ou pasta com o programa padrão do sistema."""
    if sys.platform == "win32":
        os.startfile(caminho)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(caminho)])
    else:
        subprocess.Popen(["xdg-open", str(caminho)])


# ---- Janela da chave da API ----

class DialogoChave(tk.Toplevel):
    def __init__(self, master: tk.Tk, chave_atual: str = "") -> None:
        super().__init__(master)
        self.title("Configurar chave da API")
        self.resizable(False, False)
        self.transient(master)
        self.chave: str | None = None

        f = ttk.Frame(self, padding=20)
        f.pack(fill="both", expand=True)
        ttk.Label(
            f,
            text="Cole aqui a chave da API da Anthropic (Claude).\n"
                 "Ela fica salva neste computador — só é preciso fazer isso uma vez.",
            justify="left",
        ).pack(anchor="w")
        self.var = tk.StringVar(value=chave_atual)
        entrada = ttk.Entry(f, textvariable=self.var, width=60, show="•")
        entrada.pack(fill="x", pady=(12, 4))
        entrada.focus_set()
        self.mostrar = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            f, text="Mostrar chave", variable=self.mostrar,
            command=lambda: entrada.config(show="" if self.mostrar.get() else "•"),
        ).pack(anchor="w")
        self.aviso = ttk.Label(f, text="", foreground="#b00020", wraplength=460, justify="left")
        self.aviso.pack(anchor="w", pady=(8, 0))

        b = ttk.Frame(f)
        b.pack(fill="x", pady=(12, 0))
        self.ok = ttk.Button(b, text="Salvar", command=self._salvar)
        self.ok.pack(side="right")
        ttk.Button(b, text="Cancelar", command=self.destroy).pack(side="right", padx=8)
        self.bind("<Return>", lambda _e: self._salvar())
        self.grab_set()

    def _salvar(self) -> None:
        chave = self.var.get().strip()
        if not chave:
            self.aviso.config(text="Cole a chave antes de salvar.")
            return
        self.aviso.config(text="Verificando a chave…", foreground="#555")
        self.ok.config(state="disabled")
        self.update_idletasks()
        erro = verificar_chave(chave)
        self.ok.config(state="normal")
        if erro:
            self.aviso.config(text=erro, foreground="#b00020")
            return
        self.chave = chave
        self.destroy()


# ---- Janela principal ----

class App(tk.Tk):
    def __init__(self, arquivo_registro: Path) -> None:
        super().__init__()
        self.title(f"{TITULO} — versão {VERSAO}")
        self.minsize(720, 560)
        self.arquivo_registro = arquivo_registro
        self.cfg = carregar_config()
        self.eventos: queue.Queue = queue.Queue()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.tarefa: asyncio.Task | None = None
        self.rodando = False
        self.resultado: Resultado | None = None
        self.fechar_ao_terminar = False

        estilo = ttk.Style(self)
        if "vista" in estilo.theme_names():
            estilo.theme_use("vista")
        estilo.configure("Titulo.TLabel", font=("Segoe UI", 15, "bold"))
        estilo.configure("Grande.TButton", font=("Segoe UI", 11, "bold"), padding=(18, 8))

        self._montar()
        self.protocol("WM_DELETE_WINDOW", self._fechar)
        self.after(100, self._ler_eventos)
        if not self.cfg.get("api_key"):
            self.after(300, self._pedir_chave)

    # -- layout --

    def _montar(self) -> None:
        f = ttk.Frame(self, padding=20)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)

        topo = ttk.Frame(f)
        topo.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 16))
        ttk.Label(topo, text=TITULO, style="Titulo.TLabel").pack(side="left")
        ttk.Button(topo, text="Chave da API…", command=self._pedir_chave).pack(side="right")

        ttk.Label(f, text="1. Planilha:").grid(row=1, column=0, sticky="w")
        self.var_planilha = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_planilha, state="readonly").grid(
            row=1, column=1, sticky="ew", padx=8)
        self.btn_planilha = ttk.Button(f, text="Escolher…", command=self._escolher_planilha)
        self.btn_planilha.grid(row=1, column=2)
        self.lbl_info = ttk.Label(f, text="Escolha o arquivo .xlsx com os links dos leilões.",
                                  foreground="#555")
        self.lbl_info.grid(row=2, column=1, sticky="w", padx=8, pady=(2, 10))

        ttk.Label(f, text="2. Salvar em:").grid(row=3, column=0, sticky="w")
        self.var_pasta = tk.StringVar(value=self.cfg.get("pasta_saida", ""))
        ttk.Entry(f, textvariable=self.var_pasta, state="readonly").grid(
            row=3, column=1, sticky="ew", padx=8)
        self.btn_pasta = ttk.Button(f, text="Escolher…", command=self._escolher_pasta)
        self.btn_pasta.grid(row=3, column=2)
        ttk.Label(f, text="A planilha original não é alterada: uma cópia preenchida é salva nesta pasta.",
                  foreground="#555").grid(row=4, column=1, sticky="w", padx=8, pady=(2, 14))

        botoes = ttk.Frame(f)
        botoes.grid(row=5, column=0, columnspan=3, sticky="w")
        self.btn_iniciar = ttk.Button(botoes, text="3. Iniciar", style="Grande.TButton",
                                      command=self._iniciar)
        self.btn_iniciar.pack(side="left")
        self.btn_parar = ttk.Button(botoes, text="Parar", command=self._parar, state="disabled")
        self.btn_parar.pack(side="left", padx=10)

        self.lbl_aviso = ttk.Label(
            f, foreground="#8a5a00", wraplength=660, justify="left",
            text="Durante o processamento uma janela do Chrome vai abrir sozinha. Não feche nem "
                 "mexa nela. Se aparecer “Confirme que você é humano”, clique na caixa.",
        )
        self.lbl_aviso.grid(row=6, column=0, columnspan=3, sticky="w", pady=(14, 8))

        self.barra = ttk.Progressbar(f, mode="determinate")
        self.barra.grid(row=7, column=0, columnspan=3, sticky="ew")
        self.lbl_status = ttk.Label(f, text="Pronto.")
        self.lbl_status.grid(row=8, column=0, columnspan=3, sticky="w", pady=(4, 10))

        tabela = ttk.Frame(f)
        tabela.grid(row=9, column=0, columnspan=3, sticky="nsew")
        f.rowconfigure(9, weight=1)
        self.tree = ttk.Treeview(tabela, columns=("situacao", "link"), show="headings", height=10)
        self.tree.heading("situacao", text="Situação")
        self.tree.heading("link", text="Leilão (clique duas vezes para abrir)")
        self.tree.column("situacao", width=280, stretch=False)
        self.tree.column("link", width=380)
        self.tree.tag_configure("ok", foreground="#1b7f2a")
        self.tree.tag_configure("removido", foreground="#777")
        self.tree.tag_configure("revisar", foreground="#b00020")
        sb = ttk.Scrollbar(tabela, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self._abrir_link)

        fim = ttk.Frame(f)
        fim.grid(row=10, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        self.btn_abrir_planilha = ttk.Button(fim, text="Abrir planilha preenchida",
                                             command=self._abrir_saida, state="disabled")
        self.btn_abrir_planilha.pack(side="left")
        self.btn_abrir_pasta = ttk.Button(fim, text="Abrir pasta", state="disabled",
                                          command=lambda: abrir(self.resultado.saida.parent))
        self.btn_abrir_pasta.pack(side="left", padx=8)

    # -- escolhas --

    def _pedir_chave(self) -> None:
        d = DialogoChave(self, self.cfg.get("api_key", ""))
        self.wait_window(d)
        if d.chave:
            self.cfg["api_key"] = d.chave
            salvar_config(self.cfg)
            messagebox.showinfo(TITULO, "Chave salva.", parent=self)

    def _escolher_planilha(self) -> None:
        caminho = filedialog.askopenfilename(
            title="Escolha a planilha de leilões",
            filetypes=[("Planilha do Excel", "*.xlsx")],
            initialdir=self.cfg.get("pasta_planilha") or str(Path.home()),
        )
        if not caminho:
            return
        p = Path(caminho)
        try:
            novos, feitos = contar_links(p)
        except Exception as exc:
            log.exception("não abriu a planilha")
            messagebox.showerror(TITULO, f"Não consegui abrir esta planilha.\n\n{exc}", parent=self)
            return
        self.var_planilha.set(str(p))
        self.cfg["pasta_planilha"] = str(p.parent)
        if not self.var_pasta.get():
            self.var_pasta.set(str(p.parent))
        salvar_config(self.cfg)
        if novos == 0:
            texto = f"Nenhum leilão novo para preencher ({feitos} já preenchidos)."
        else:
            texto = f"{novos} leilão(ões) para preencher"
            texto += f" · {feitos} já preenchido(s) serão mantidos." if feitos else "."
        self.lbl_info.config(text=texto, foreground="#1b7f2a" if novos else "#555")

    def _escolher_pasta(self) -> None:
        pasta = filedialog.askdirectory(title="Onde salvar a planilha preenchida",
                                        initialdir=self.var_pasta.get() or str(Path.home()))
        if pasta:
            self.var_pasta.set(pasta)
            self.cfg["pasta_saida"] = pasta
            salvar_config(self.cfg)

    # -- execução --

    def _iniciar(self) -> None:
        planilha, pasta = self.var_planilha.get(), self.var_pasta.get()
        if not self.cfg.get("api_key"):
            self._pedir_chave()
            if not self.cfg.get("api_key"):
                return
        if not planilha:
            messagebox.showwarning(TITULO, "Escolha a planilha primeiro (passo 1).", parent=self)
            return
        if not pasta:
            messagebox.showwarning(TITULO, "Escolha onde salvar (passo 2).", parent=self)
            return
        if not Path(planilha).exists():
            messagebox.showerror(TITULO, "A planilha escolhida não existe mais.", parent=self)
            return
        if not chrome_instalado():
            messagebox.showerror(
                TITULO, "O Google Chrome não está instalado neste computador.\n\n"
                        "Instale em google.com/chrome e tente de novo.", parent=self)
            return

        self.tree.delete(*self.tree.get_children())
        self.barra.config(value=0, maximum=1)
        self.lbl_status.config(text="Preparando…")
        self.resultado = None
        self._travar(True)
        threading.Thread(target=self._trabalho, args=(Path(planilha), Path(pasta)),
                         daemon=True).start()

    def _trabalho(self, planilha: Path, pasta: Path) -> None:
        """Roda numa thread separada: a janela continua respondendo."""
        async def principal() -> Resultado:
            self.loop = asyncio.get_running_loop()
            self.tarefa = asyncio.current_task()
            return await processar(
                planilha, pasta, self.cfg["api_key"],
                on_progress=lambda p: self.eventos.put(("progresso", p)),
                on_etapa=lambda msg: self.eventos.put(("etapa", msg)),
            )

        try:
            res = asyncio.run(principal())
            self.eventos.put(("fim", res))
        except asyncio.CancelledError:  # parou antes de começar a processar
            self.eventos.put(("cancelado", None))
        except Exception as exc:
            log.exception("falha na execução")
            self.eventos.put(("falha", exc))

    def _parar(self) -> None:
        if self.loop and self.tarefa and messagebox.askyesno(
                TITULO, "Parar agora? O que já foi preenchido fica salvo.", parent=self):
            self.lbl_status.config(text="Parando… (salvando o que já foi feito)")
            self.btn_parar.config(state="disabled")
            self.loop.call_soon_threadsafe(self.tarefa.cancel)

    def _ler_eventos(self) -> None:
        try:
            while True:
                tipo, dado = self.eventos.get_nowait()
                if tipo == "etapa":
                    self.lbl_status.config(text=dado)
                elif tipo == "progresso":
                    self._progresso(dado)
                elif tipo == "fim":
                    self._terminou(dado)
                elif tipo == "falha":
                    self._falhou(dado)
                elif tipo == "cancelado":
                    self._travar(False)
                    self.lbl_status.config(text="Interrompido antes de começar.")
                if tipo in ("fim", "falha", "cancelado") and self.fechar_ao_terminar:
                    self.destroy()
                    return
        except queue.Empty:
            pass
        self.after(100, self._ler_eventos)

    def _progresso(self, p: Progress) -> None:
        self.barra.config(maximum=p.total, value=p.done)
        self.lbl_status.config(text=f"Leilão {p.done} de {p.total}…")
        tag = {"gravado": "ok", "removido": "removido"}.get(p.status, "revisar")
        self.tree.insert("", "end", values=(descrever(p.status, p.erro), p.url), tags=(tag,))
        self.tree.yview_moveto(1)

    def _terminou(self, r: Resultado) -> None:
        self.resultado = r
        self._travar(False)
        if self.fechar_ao_terminar:
            return
        self.btn_abrir_planilha.config(state="normal")
        self.btn_abrir_pasta.config(state="normal")
        if r.total == 0:
            self.lbl_status.config(text="Nada para preencher: todos os leilões já estavam preenchidos.")
            messagebox.showinfo(TITULO, "Todos os leilões desta planilha já estavam preenchidos.\n\n"
                                        "Uma cópia foi salva mesmo assim.", parent=self)
            return
        self.barra.config(value=self.barra["maximum"])
        partes = [f"{r.preenchidos} preenchido(s)"]
        if r.revisar:
            partes.append(f"{len(r.revisar)} para conferir à mão (em vermelho)")
        if r.removidos:
            partes.append(f"{r.removidos} encerrado(s)")
        resumo = ", ".join(partes) + "."
        titulo = "Interrompido" if r.cancelado else "Concluído"
        self.lbl_status.config(text=f"{titulo}: {resumo}")
        messagebox.showinfo(
            TITULO,
            f"{titulo}!\n\n{resumo}\n\nPlanilha salva em:\n{r.saida}\n\n"
            "As células em amarelo foram lidas com pouca certeza — vale conferir.",
            parent=self,
        )

    def _falhou(self, exc: Exception) -> None:
        self._travar(False)
        if self.fechar_ao_terminar:
            return
        self.lbl_status.config(text="Ocorreu um erro.")
        texto = str(exc)
        if "Executable doesn't exist" in texto or "chrome" in texto.lower() and "not found" in texto.lower():
            texto = "Não encontrei o Google Chrome. Instale em google.com/chrome."
        elif "Permission denied" in texto or "PermissionError" in type(exc).__name__:
            texto = "Não consegui salvar. Feche a planilha no Excel e tente de novo."
        messagebox.showerror(
            TITULO, f"Ocorreu um erro:\n\n{texto}\n\nDetalhes técnicos em:\n{self.arquivo_registro}",
            parent=self)

    def _travar(self, rodando: bool) -> None:
        self.rodando = rodando
        estado = "disabled" if rodando else "normal"
        for b in (self.btn_iniciar, self.btn_planilha, self.btn_pasta):
            b.config(state=estado)
        self.btn_parar.config(state="normal" if rodando else "disabled")
        if rodando:
            self.btn_abrir_planilha.config(state="disabled")
            self.btn_abrir_pasta.config(state="disabled")

    def _abrir_link(self, _evento) -> None:
        item = self.tree.focus()
        if item:
            webbrowser.open(self.tree.item(item, "values")[1])

    def _abrir_saida(self) -> None:
        if self.resultado:
            try:
                abrir(self.resultado.saida)
            except Exception as exc:
                messagebox.showerror(TITULO, f"Não consegui abrir o arquivo.\n\n{exc}", parent=self)

    def _fechar(self) -> None:
        if not self.rodando:
            self.destroy()
            return
        if messagebox.askyesno(TITULO, "O processamento ainda está rodando. Parar e fechar?\n"
                                       "(O que já foi preenchido fica salvo.)", parent=self):
            # para, espera salvar a planilha e só então fecha (em _ler_eventos)
            self.fechar_ao_terminar = True
            self.lbl_status.config(text="Salvando e fechando…")
            if self.loop and self.tarefa:
                self.loop.call_soon_threadsafe(self.tarefa.cancel)


def main() -> None:
    # Sem console (.exe com --windowed) não existem stdout/stderr.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if sys.platform == "win32":
        try:  # texto nítido em telas com zoom
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    arquivo = configurar_registro()
    App(arquivo).mainloop()
