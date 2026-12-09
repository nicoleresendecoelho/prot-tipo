"""
PROTÓTIPO - Controle de estoque de ampolas
Tecnologias: Python + SQLite + Streamlit
Rodar:  streamlit run app.py

IDEIA CENTRAL: guardamos tudo em MICROLITROS (µL), sempre números INTEIROS.
  2 ml = 2000 µL | 0,2 ml = 200 µL | 0,1 ml = 100 µL
Assim nunca aparece erro de arredondamento (0.1 + 0.2 != 0.3 em decimais do computador).
Só convertemos para "ml" na hora de mostrar na tela.
"""
import sqlite3
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

import pandas as pd
import streamlit as st

ARQUIVO_BANCO = "prototipo.db"
DIAS_ALERTA_VALIDADE = 30

st.set_page_config(page_title="Estoque de Ampolas", page_icon="💉", layout="centered")


# ---------------------------------------------------------------- utilidades
def ml_para_ul(valor_ml: float) -> int:
    d = Decimal(str(valor_ml))
    return int((d * 1000).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def fmt_ml(ul: int) -> str:
    ml = (Decimal(int(ul)) / 1000).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{ml}".replace(".", ",") + " ml"


def fmt_data(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d/%m/%Y")


def texto_ampolas(saldo_ul: int, ul_por_ampola: int) -> str:
    cheias, resto = divmod(max(saldo_ul, 0), ul_por_ampola)
    if resto == 0:
        return f"{cheias} ampola(s) cheia(s)"
    if cheias == 0:
        return f"só a ampola aberta ({fmt_ml(resto)})"
    return f"{cheias} cheia(s) + {fmt_ml(resto)} na aberta"


# ------------------------------------------------------------- banco de dados
def conectar() -> sqlite3.Connection:
    con = sqlite3.connect(ARQUIVO_BANCO)
    con.row_factory = sqlite3.Row
    return con


def criar_tabelas() -> None:
    with conectar() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS lotes (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                medicamento    TEXT    NOT NULL,
                lote           TEXT    NOT NULL,
                validade       TEXT    NOT NULL,   -- AAAA-MM-DD
                ampolas        INTEGER NOT NULL,
                ul_por_ampola  INTEGER NOT NULL,
                UNIQUE (medicamento, lote)
            );
            CREATE TABLE IF NOT EXISTS aplicacoes (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                lote_id      INTEGER NOT NULL REFERENCES lotes(id),
                dose_ul      INTEGER NOT NULL,
                aplicado_em  TEXT    NOT NULL,     -- em quem/onde foi aplicado
                responsavel  TEXT    NOT NULL,
                data         TEXT    NOT NULL      -- AAAA-MM-DD
            );
            """
        )


def lotes_com_saldo() -> pd.DataFrame:
    sql = """
        SELECT l.id, l.medicamento, l.lote, l.validade, l.ampolas, l.ul_por_ampola,
               l.ampolas * l.ul_por_ampola
                 - COALESCE((SELECT SUM(a.dose_ul) FROM aplicacoes a WHERE a.lote_id = l.id), 0)
                 AS saldo_ul
        FROM lotes l
        ORDER BY l.validade, l.medicamento
    """
    with conectar() as con:
        return pd.read_sql_query(sql, con)


def inserir_lote(medicamento, lote, validade, ampolas, ml_por_ampola) -> None:
    with conectar() as con:
        con.execute(
            "INSERT INTO lotes (medicamento, lote, validade, ampolas, ul_por_ampola) "
            "VALUES (?, ?, ?, ?, ?)",
            (medicamento.strip(), lote.strip().upper(), validade.isoformat(),
             ampolas, ml_para_ul(ml_por_ampola)),
        )


def inserir_aplicacao(lote_id, dose_ul, aplicado_em, responsavel) -> None:
    with conectar() as con:
        con.execute(
            "INSERT INTO aplicacoes (lote_id, dose_ul, aplicado_em, responsavel, data) "
            "VALUES (?, ?, ?, ?, ?)",
            (lote_id, dose_ul, aplicado_em.strip(), responsavel.strip(), date.today().isoformat()),
        )


def historico() -> pd.DataFrame:
    sql = """
        SELECT a.data, l.medicamento, l.lote, a.dose_ul, a.aplicado_em, a.responsavel
        FROM aplicacoes a JOIN lotes l ON l.id = a.lote_id
        ORDER BY a.id DESC
    """
    with conectar() as con:
        return pd.read_sql_query(sql, con)


def carregar_exemplos() -> None:
    hoje = date.today()
    try:
        inserir_lote("Medicamento A", "A123", hoje + timedelta(days=400), 10, 2.0)
        inserir_lote("Medicamento A", "A099", hoje + timedelta(days=20), 3, 2.0)
        inserir_lote("Medicamento B", "B777", hoje + timedelta(days=200), 5, 2.0)
    except sqlite3.IntegrityError:
        return 
    df = lotes_com_saldo()
    for _, linha in df.iterrows():
        inserir_aplicacao(int(linha["id"]), 200, "Exemplo 1", "Equipe")
        inserir_aplicacao(int(linha["id"]), 100, "Exemplo 2", "Equipe")


# ----------------------------------------------------------------- telas
def tela_painel() -> None:
    st.title("📊 Estoque atual")
    df = lotes_com_saldo()
    if df.empty:
        st.info("Nenhum lote cadastrado ainda. Use **Registrar entrada** no menu.")
        return

    hoje = date.today()
    df["validade_d"] = df["validade"].apply(date.fromisoformat)
    df["vencido"] = df["validade_d"] < hoje
    df["vence_logo"] = (~df["vencido"]) & (df["validade_d"] <= hoje + timedelta(days=DIAS_ALERTA_VALIDADE))
    utilizavel = df[(~df["vencido"]) & (df["saldo_ul"] > 0)]

    c1, c2, c3 = st.columns(3)
    c1.metric("Disponível (não vencido)", fmt_ml(int(utilizavel["saldo_ul"].sum())))
    c2.metric("Lotes com saldo", len(utilizavel))
    c3.metric(f"Vencem em {DIAS_ALERTA_VALIDADE} dias", int((df["vence_logo"] & (df["saldo_ul"] > 0)).sum()))

    if (df["vencido"] & (df["saldo_ul"] > 0)).any():
        st.error("⚠️ Há lote(s) VENCIDO(S) com saldo. Não aplicar e separar para descarte.")
    if (df["vence_logo"] & (df["saldo_ul"] > 0)).any():
        st.warning("⏰ Há lote(s) perto do vencimento. Use esses primeiro.")

    def situacao(l):
        if l["saldo_ul"] <= 0:
            return "Esgotado"
        if l["vencido"]:
            return "VENCIDO"
        if l["vence_logo"]:
            return "Vence em breve"
        return "OK"

    tabela = pd.DataFrame({
        "Medicamento": df["medicamento"],
        "Lote": df["lote"],
        "Validade": df["validade"].apply(fmt_data),
        "Saldo": df["saldo_ul"].apply(fmt_ml),
        "Em ampolas": [texto_ampolas(s, u) for s, u in zip(df["saldo_ul"], df["ul_por_ampola"])],
        "Situação": df.apply(situacao, axis=1),
    })
    st.subheader("Lotes (o que vence primeiro aparece primeiro)")
    st.dataframe(tabela, hide_index=True)

    st.subheader("Saldo por lote (ml)")
    grafico = pd.DataFrame({"Lote": df["medicamento"] + " " + df["lote"], "ml": df["saldo_ul"] / 1000})
    st.bar_chart(grafico.set_index("Lote"))

    with st.expander("Últimas aplicações"):
        h = historico()
        if h.empty:
            st.write("Nenhuma aplicação registrada.")
        else:
            h["data"] = h["data"].apply(fmt_data)
            h["dose_ul"] = h["dose_ul"].apply(fmt_ml)
            h.columns = ["Data", "Medicamento", "Lote", "Dose", "Aplicado em", "Responsável"]
            st.dataframe(h.head(30), hide_index=True)


def tela_entrada() -> None:
    st.title("📥 Registrar entrada")
    st.caption("Quando chegam ampolas novas (doação ou compra).")
    with st.form("form_entrada", clear_on_submit=True):
        medicamento = st.text_input("Medicamento")
        lote = st.text_input("Número do lote")
        validade = st.date_input("Validade", value=date.today() + timedelta(days=365), format="DD/MM/YYYY")
        ampolas = st.number_input("Quantidade de ampolas", min_value=1, value=1, step=1)
        ml_ampola = st.number_input("Volume de cada ampola (ml)", min_value=0.1, value=2.0, step=0.5)
        enviar = st.form_submit_button("Salvar entrada")

    if enviar:
        if not medicamento.strip() or not lote.strip():
            st.error("Preencha o medicamento e o lote.")
        else:
            try:
                inserir_lote(medicamento, lote, validade, int(ampolas), ml_ampola)
                st.success(f"Entrada salva: {int(ampolas)} ampola(s) = {fmt_ml(ml_para_ul(ml_ampola) * int(ampolas))}.")
            except sqlite3.IntegrityError:
                st.error("Esse medicamento + lote já existe.")


def tela_aplicacao() -> None:
    st.title("💉 Registrar aplicação")
    df = lotes_com_saldo()
    hoje = date.today().isoformat()
    disponiveis = df[(df["saldo_ul"] > 0) & (df["validade"] >= hoje)]
    if disponiveis.empty:
        st.warning("Não há lotes disponíveis (sem saldo ou vencidos).")
        return

    opcoes = {
        int(l["id"]): f'{l["medicamento"]} | lote {l["lote"]} | val. {fmt_data(l["validade"])} | saldo {fmt_ml(l["saldo_ul"])}'
        for _, l in disponiveis.iterrows()
    }
    lote_id = st.selectbox("Lote", list(opcoes.keys()), format_func=lambda i: opcoes[i])
    saldo = int(disponiveis.loc[disponiveis["id"] == lote_id, "saldo_ul"].iloc[0])

    dose_ml = st.number_input("Dose aplicada (ml)", min_value=0.05, max_value=2.0, value=0.2, step=0.05, format="%.2f")
    aplicado_em = st.text_input("Aplicado em (nome/identificação)")
    responsavel = st.text_input("Responsável pela aplicação")

    if st.button("Registrar aplicação"):
        dose_ul = ml_para_ul(dose_ml)
        if not aplicado_em.strip() or not responsavel.strip():
            st.error("Preencha 'aplicado em' e o responsável.")
        elif dose_ul > saldo:
            st.error(f"Saldo insuficiente neste lote. Restam {fmt_ml(saldo)}.")
        else:
            inserir_aplicacao(int(lote_id), dose_ul, aplicado_em, responsavel)
            st.success(f"Aplicação registrada. Sobram {fmt_ml(saldo - dose_ul)} neste lote.")


# ------------------------------------------------------------------ main
criar_tabelas()
st.sidebar.title("💉 Estoque de Ampolas")
pagina = st.sidebar.radio("Menu", ["Painel", "Registrar entrada", "Registrar aplicação"])
st.sidebar.divider()
if st.sidebar.button("Carregar dados de exemplo"):
    carregar_exemplos()
    st.sidebar.success("Exemplos carregados.")

if pagina == "Painel":
    tela_painel()
elif pagina == "Registrar entrada":
    tela_entrada()
else:
    tela_aplicacao()