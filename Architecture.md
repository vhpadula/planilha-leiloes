# Architecture.md — Automação de Leilões Imobiliários

## Visão geral

Sistema de extração e preenchimento automatizado de dados de leilões imobiliários.
Recebe uma lista de links, extrai dados via scraping + Claude API, complementa com
dados do Quinto Andar/VivaReal e grava diretamente na planilha do advogado.

---

## Diagrama de componentes

```
┌─────────────────────────────────────────────────────────────┐
│                        CLI / Entrada                        │
│            python main.py --planilha leiloes.xlsx           │
└─────────────────────────┬───────────────────────────────────┘
                          │ lê links das colunas D+
                          ▼
┌─────────────────────────────────────────────────────────────┐
│                     Orchestrator                            │
│  • Monta fila de links no SQLite                            │
│  • Controla concorrência (asyncio)                          │
│  • Retry com backoff exponencial                            │
│  • Exibe progresso (tqdm)                                   │
│  • Retoma de onde parou (fila persistente)                  │
└──────────┬──────────────────────────┬───────────────────────┘
           │                          │
           ▼                          ▼
┌──────────────────┐       ┌──────────────────────────────────┐
│  Scraper         │       │  Banco de Estado (SQLite)         │
│  (Playwright)    │       │  tabela: jobs                     │
│                  │       │  colunas: url, status, col_idx,   │
│  • Renderiza JS  │       │           aba, json_result,       │
│  • Detecta bloq. │       │           erro, tentativas        │
│  • Extrai texto  │       └──────────────────────────────────┘
│  • Retorna HTML  │
│    limpo         │
└──────────┬───────┘
           │ texto limpo da página
           ▼
┌─────────────────────────────────────────────────────────────┐
│                     Claude API                              │
│  Modelo: claude-sonnet-4-6 (Batch API para lotes)           │
│                                                             │
│  Input:  system prompt + texto da página                    │
│  Output: JSON com 11 campos + confiança por campo           │
│                                                             │
│  Custo estimado: ~$5/mês para 500 imóveis (Batch -50%)      │
└──────────┬──────────────────────────────────────────────────┘
           │ JSON validado
           ▼
┌─────────────────────────────────────────────────────────────┐
│                   Validador de JSON                         │
│  • Schema obrigatório (Pydantic)                            │
│  • Campos com confiança "baixa" → marcação amarela          │
│  • Campos nulos → célula vazia (não string)                 │
│  • Falha de schema → job vai para status "revisão"          │
└──────────┬──────────────────────────────────────────────────┘
           │ dados válidos
           ▼
┌─────────────────────────────────────────────────────────────┐
│               Buscador Complementar                         │
│  Quinto Andar → VivaReal → OLX → marca "busca manual"       │
│                                                             │
│  Estratégia: Playwright com perfil de browser persistente   │
│  Busca por endereço, valida bairro, extrai:                 │
│  • Valor m² (5º andar)                                      │
│  • IPTU mensal                                              │
│  • Condomínio mensal                                        │
└──────────┬──────────────────────────────────────────────────┘
           │ dados complementares
           ▼
┌─────────────────────────────────────────────────────────────┐
│                  Writer (openpyxl)                          │
│  • Abre planilha existente (load_workbook)                  │
│  • Detecta aba: Judiciais ou Extrajudiciais                 │
│  • Encontra próxima coluna vazia a partir de D              │
│  • Grava linha a linha respeitando o mapa de linhas         │
│  • Adiciona hiperlink na célula de endereço                 │
│  • Pinta amarelo campos com confiança baixa                 │
│  • Salva (wb.save) após cada imóvel                         │
│  • NUNCA escreve abaixo da linha limite de cada aba         │
└─────────────────────────────────────────────────────────────┘
```

---

## Estrutura de arquivos

```
leiloes-automation/
├── CLAUDE.md               # Instruções para o agente de IA
├── Architecture.md         # Este arquivo
├── main.py                 # Ponto de entrada CLI
├── requirements.txt
│
├── core/
│   ├── orchestrator.py     # Fila, retry, progresso
│   ├── scraper.py          # Playwright, extração de texto
│   ├── extractor.py        # Claude API, prompt, parsing JSON
│   ├── validator.py        # Pydantic schema, confiança
│   ├── complement.py       # Quinto Andar / VivaReal
│   └── writer.py           # openpyxl, mapa de linhas, hiperlinks
│
├── db/
│   └── state.py            # SQLite via aiosqlite (fila persistente)
│
├── config/
│   └── settings.py         # Env vars, constantes, mapa de linhas
│
├── prompts/
│   └── extractor.txt       # System prompt para Claude API
│
└── logs/
    └── .gitkeep
```

---

## Mapa de linhas por aba

Centralizado em `config/settings.py` para ser a única fonte da verdade:

```python
ROW_MAP = {
    "Judiciais": {
        "start_data_row": 3,
        "max_write_row": 16,      # linha do Condomínio — NUNCA passar disso
        "fields": {
            "endereco":       3,
            "apartamento":    4,
            "bairro":         5,
            "area_util":      6,
            "matricula":      7,
            "contribuinte":   8,
            # linha 9 = em branco
            "data_2a_praca":  10,
            "valor_2a_praca": 11,
            # linha 12 = em branco
            "processo":       13,
            "valor_m2":       14,
            "iptu":           15,
            "condominio":     16,
        }
    },
    "Extrajudiciais": {
        "start_data_row": 2,
        "max_write_row": 15,      # linha do Condomínio — NUNCA passar disso
        "fields": {
            "endereco":       2,
            "apartamento":    3,
            "bairro":         4,
            "area_util":      5,
            "matricula":      6,
            "contribuinte":   7,
            # linha 8 = em branco
            "data_2a_praca":  9,
            "valor_2a_praca": 10,
            # linha 11 = em branco
            "banco":          12,
            "valor_m2":       13,
            "iptu":           14,
            "condominio":     15,
        }
    }
}

FIRST_DATA_COL = 4   # coluna D
```

---

## Schema Pydantic de validação

```python
from pydantic import BaseModel
from typing import Literal, Optional
from datetime import date

class ConfiancaModel(BaseModel):
    endereco: Literal["alta", "media", "baixa"]
    apartamento: Literal["alta", "media", "baixa"]
    bairro: Literal["alta", "media", "baixa"]
    area_util: Literal["alta", "media", "baixa"]
    matricula: Literal["alta", "media", "baixa"]
    contribuinte: Literal["alta", "media", "baixa"]
    data_2a_praca: Literal["alta", "media", "baixa"]
    valor_2a_praca: Literal["alta", "media", "baixa"]
    processo: Literal["alta", "media", "baixa"]
    banco: Literal["alta", "media", "baixa"]

class LeilaoData(BaseModel):
    tipo: Literal["judicial", "extrajudicial"]
    endereco: str
    apartamento: Optional[str]
    bairro: str
    area_util: float
    matricula: Optional[str]
    contribuinte: Optional[str]
    data_2a_praca: date
    valor_2a_praca: float
    processo: Optional[str]       # apenas judiciais
    banco: Optional[str]          # apenas extrajudiciais
    confianca: ConfiancaModel
```

---

## Tabela SQLite de estado

```sql
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    url         TEXT NOT NULL UNIQUE,
    aba         TEXT,                -- 'Judiciais' | 'Extrajudiciais' | NULL
    col_idx     INTEGER,             -- índice da coluna na planilha (None até gravar)
    status      TEXT DEFAULT 'pendente',
                                     -- pendente | scraping | extraindo |
                                     -- complementando | gravado | revisão | erro
    tentativas  INTEGER DEFAULT 0,
    json_result TEXT,                -- JSON bruto retornado pela Claude API
    erro        TEXT,                -- mensagem de erro se status = erro
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

---

## Estratégia de retry

```
Tentativa 1 → falha → aguarda 5s
Tentativa 2 → falha → aguarda 15s
Tentativa 3 → falha → aguarda 60s
Tentativa 4 → falha → status = "revisão", segue para próximo
```

Tipos de falha e comportamento:

| Tipo de falha          | Ação                                      |
|------------------------|-------------------------------------------|
| Timeout de scraping    | Retry até 3x, depois → revisão            |
| CAPTCHA detectado      | → revisão imediata (sem retry)            |
| JSON inválido da API   | Retry 1x com temperatura 0, depois → revisão |
| Quinto Andar bloqueado | Tenta VivaReal → OLX → célula em branco  |
| Erro de escrita xlsx   | Log de erro, não perde dados já extraídos |

---

## Configuração do Playwright (anti-bot)

```python
# Perfil persistente de browser para acumular cookies/histórico
browser = await p.chromium.launch_persistent_context(
    user_data_dir="./browser_profile",
    headless=True,
    viewport={"width": 1366, "height": 768},
    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) ...",
    locale="pt-BR",
    timezone_id="America/Sao_Paulo",
)

# Delay humanizado entre requisições
await asyncio.sleep(random.uniform(2.5, 6.0))
```

---

## Uso da Claude API — Batch vs Síncrono

| Modo      | Quando usar                     | Latência     | Custo      |
|-----------|---------------------------------|--------------|------------|
| **Batch** | Lotes noturnos (>10 leilões)    | até 24h      | -50%       |
| Síncrono  | Teste de 1 link, modo interativo| segundos     | preço cheio|

Para o fluxo principal (lotes mensais), usar sempre Batch API.
O orchestrator detecta automaticamente pelo tamanho da fila.

---

## Cascata de fallback para dados complementares

```
1. Quinto Andar  → busca por endereço exato
2. VivaReal      → busca por endereço + bairro
3. OLX Imóveis   → busca por endereço
4. Prefeitura SP → IPTU via consulta pública (apenas IPTU)
5. Célula vazia  → campo fica em branco para preenchimento manual
```

Cada etapa tem timeout de 15s. Se bloquear, passa para o próximo.

---

## Considerações de segurança e boas práticas

- `ANTHROPIC_API_KEY` nunca hardcoded — sempre via variável de ambiente
- Planilha original é copiada como backup antes de qualquer escrita (`leiloes_backup_YYYYMMDD.xlsx`)
- Logs rotacionados diariamente, retidos por 30 dias
- O script nunca deleta jobs do SQLite — apenas muda status
- Scraping respeitoso: delays entre requisições, sem paralelismo agressivo

---

## Como rodar

```bash
# 1. Instalar dependências
pip install -r requirements.txt
playwright install chromium

# 2. Configurar variáveis
export ANTHROPIC_API_KEY=sk-ant-...
export PLANILHA_PATH=./Possíveis_Leilões.xlsx

# 3. Alimentar a fila com os links
python main.py queue --links links.txt   # arquivo com um link por linha

# 4. Rodar (modo batch — recomendado para lotes mensais)
python main.py run --batch

# 5. Rodar (modo síncrono — para testar 1 link)
python main.py run --url https://...

# 6. Ver status da fila
python main.py status
```

---

## Decisões de design

**Por que Claude API e não regex/CSS selectors por site?**
Cada site de leilão tem estrutura diferente. Um prompt único lida com todos,
elimina manutenção de scrapers individuais e é mais resiliente a mudanças de layout.

**Por que SQLite e não arquivo de estado simples?**
Permite retomar processamentos interrompidos sem reprocessar imóveis já gravados.
Também serve como log auditável para o advogado consultar o histórico.

**Por que gravar linha a linha e não só no final?**
Garante que um erro no imóvel 89 não perca os 88 anteriores.

**Por que Batch API e não síncrono?**
Para um lote mensal de centenas de imóveis, o Batch é 50% mais barato e o
advogado não precisa dos dados em tempo real — pode rodar à noite e ter tudo pronto
de manhã.
