# CLAUDE.md — Automação de Dados de Leilões

Instruções para o agente de IA que trabalhar neste projeto.

---

## O que este projeto faz

Automatiza o preenchimento da planilha de leilões imobiliários do advogado Lourenço.
O fluxo é: **link do leilão → scraping → Claude API → planilha `.xlsx`**.

Cada leilão é um site externo (sem PDFs). O script extrai os campos definidos abaixo e grava
diretamente na planilha existente, respeitando sua estrutura.

---

## Estrutura da planilha alvo

O arquivo é `Possíveis_Leilões.xlsx` com duas abas principais:

### Aba `Judiciais`
Os imóveis ficam em **colunas** (um imóvel por coluna, a partir de `D`).
As **linhas** são fixas:

| Linha | Coluna C (rótulo)         | Campo a preencher              |
|-------|---------------------------|--------------------------------|
| 3     | Endereço                  | Logradouro e número + hiperlink do site |
| 4     | Apartamento               | Número do apartamento          |
| 5     | Bairro                    | Bairro (sem cidade)            |
| 6     | Área (útil)               | Só o número                    |
| 7     | Matrícula                 | Nº de matrícula (se houver)    |
| 8     | Contribuinte              | Nº de contribuinte (se houver) |
| 9     | *(célula em branco)*      | Deixar vazio                   |
| 10    | Data 2ª Praça             | Data sem horário               |
| 11    | Valor em 2ª Praça         | Só o número, sem R$            |
| 12    | *(célula em branco)*      | Deixar vazio                   |
| 13    | Processo                  | Nº do processo judicial        |
| 14    | Valor m2 (5º andar)       | **Preenchido via Quinto Andar** |
| 15    | IPTU                      | **Preenchido via Quinto Andar** |
| 16    | Condomínio                | **Preenchido via Quinto Andar** |

> **Linhas 14–16 são o limite do script.** As linhas 17 em diante têm fórmulas automáticas da planilha — nunca sobrescrever.

### Aba `Extrajudiciais`
Mesma lógica de colunas, mas com estrutura levemente diferente:

| Linha | Coluna C (rótulo)         | Campo a preencher              |
|-------|---------------------------|--------------------------------|
| 2     | Endereço                  | Logradouro e número + hiperlink |
| 3     | Apartamento               | Número do apartamento          |
| 4     | Bairro                    | Bairro (sem cidade)            |
| 5     | Área (útil)               | Só o número                    |
| 6     | Matrícula                 | Nº de matrícula (se houver)    |
| 7     | Contribuinte              | Nº de contribuinte (se houver) |
| 8     | *(célula em branco)*      | Deixar vazio                   |
| 9     | Data 2ª Praça             | Data sem horário               |
| 10    | Valor em 2ª Praça         | Só o número, sem R$            |
| 11    | *(célula em branco)*      | Deixar vazio                   |
| 12    | Banco                     | Nome do banco leiloador        |
| 13    | Valor m2 (5º andar)       | **Preenchido via Quinto Andar** |
| 14    | IPTU                      | **Preenchido via Quinto Andar** |
| 15    | Condomínio                | **Preenchido via Quinto Andar** |

> **Linhas 13–15 são o limite do script.** Nunca escrever abaixo disso.

---

## Campos extraídos pela Claude API

O prompt enviado ao Claude API deve retornar **sempre um JSON** com este schema:

```json
{
  "tipo": "judicial | extrajudicial",
  "endereco": "Rua das Flores, 123",
  "apartamento": "101",
  "bairro": "Consolação",
  "area_util": "67.5",
  "matricula": "34496",
  "contribuinte": "009.070.0232-3",
  "data_2a_praca": "2026-05-20",
  "valor_2a_praca": "186354.83",
  "processo": "1047998-45.2017.8.26.0100",
  "banco": "Banco Itaú",
  "confianca": {
    "endereco": "alta",
    "apartamento": "alta",
    "bairro": "media",
    "area_util": "alta",
    "matricula": "alta",
    "contribuinte": "baixa",
    "data_2a_praca": "alta",
    "valor_2a_praca": "alta",
    "processo": "alta",
    "banco": "alta"
  }
}
```

**Regras de extração:**
- Campos ausentes na página: retornar `null` (não string vazia)
- `area_util` e `valor_2a_praca`: apenas o número, sem unidade
- `data_2a_praca`: formato ISO `YYYY-MM-DD`
- `tipo`: inferir pelo contexto da página (menção a "processo" = judicial; "banco" = extrajudicial)
- `banco`: apenas para extrajudiciais; null para judiciais
- `processo`: apenas para judiciais; null para extrajudiciais
- `confianca`: `"alta"` quando inequívoco, `"media"` quando inferido, `"baixa"` quando incerto

---

## Prompt padrão para a Claude API

```
Você é um extrator de dados de leilões imobiliários brasileiros.
Analise o conteúdo HTML da página abaixo e retorne SOMENTE um JSON válido,
sem explicações, sem markdown, sem texto adicional.

Extraia exatamente estes campos:
- tipo: "judicial" se houver nº de processo, "extrajudicial" se houver banco leiloador
- endereco: logradouro e número apenas (sem cidade, sem bairro, sem CEP)
- apartamento: número do apartamento ou unidade (null se casa/terreno)
- bairro: nome do bairro (sem cidade)
- area_util: número da área útil em m² (apenas o número)
- matricula: número de matrícula do imóvel (null se não mencionado)
- contribuinte: número do contribuinte/IPTU (null se não mencionado)
- data_2a_praca: data da 2ª praça no formato YYYY-MM-DD (sem horário)
- valor_2a_praca: valor da 2ª praça (apenas o número, sem R$ ou pontos de milhar)
- processo: número do processo judicial (null se extrajudicial)
- banco: banco leiloador (null se judicial)
- confianca: objeto com a confiança de cada campo ("alta", "media" ou "baixa")

Conteúdo da página:
{PAGE_TEXT}
```

---

## Regras de escrita na planilha

1. **Nunca sobrescrever células com valor** sem flag de confirmação
2. **Hiperlink no endereço**: a célula de endereço deve ter o texto do logradouro e o link do leilão como hyperlink openpyxl
3. **Data**: gravar como `datetime.date` (openpyxl formata automaticamente)
4. **Valor**: gravar como `float`, não como string
5. **Campos nulos**: deixar célula vazia (não gravar string "null" ou "N/A")
6. **Confiança baixa**: pintar a célula de amarelo (`FFFF00`) para revisão manual
7. **Novo imóvel**: sempre adicionar na próxima coluna vazia (a partir de `D`)

---

## Comportamento esperado do orchestrator

```
Para cada link na fila:
  1. Playwright abre o link e extrai o texto limpo da página
  2. Texto é enviado à Claude API (Batch quando possível)
  3. JSON retornado é validado contra o schema
  4. Campos com confiança baixa são marcados em amarelo
  5. Dados são gravados na aba correta da planilha
  6. Busca complementar no Quinto Andar/VivaReal para m², IPTU, condomínio
  7. Status do item é gravado no banco SQLite (ok | revisão | erro)
  8. Progresso é exibido no terminal via tqdm
```

---

## O que NUNCA fazer

- Não sobrescrever linhas 17+ em Judiciais nem 16+ em Extrajudiciais
- Não gravar valores calculados (fórmulas já existem na planilha)
- Não remover formatação existente das células
- Não fechar o workbook sem salvar
- Não travar o script inteiro por causa de um único leilão com erro

---

## Variáveis de ambiente necessárias

```bash
ANTHROPIC_API_KEY=sk-ant-...   # Obrigatório
PLANILHA_PATH=./Possíveis_Leilões.xlsx
LOG_LEVEL=INFO                 # DEBUG para desenvolvimento
```

---

## Dependências principais

```
anthropic
playwright
beautifulsoup4
openpyxl
aiosqlite
tqdm
python-dateutil
```
