#!/usr/bin/env python3
"""Gera o post semanal "Panorama das vagas" a partir do jobs.json publicado no site.

Só conta e compara números; não usa IA. Grava dois arquivos em posts/panorama/:
  AAAA-MM-DD.md    texto do post (front matter + Markdown), revisado no PR
  AAAA-MM-DD.json  resumo numérico, usado para comparar com a semana seguinte

Uso:
  python etl/panorama.py                          # baixa https://h2.wendelneves.com.br/data/jobs.json
  python etl/panorama.py --local public/data/jobs.json
"""
import argparse, collections, datetime as dt, json, sys, urllib.request
from pathlib import Path
from statistics import median, quantiles

URL = "https://h2.wendelneves.com.br/data/jobs.json"
SITE = "https://h2.wendelneves.com.br"
RAIZ = Path(__file__).resolve().parent.parent
PASTA = RAIZ / "posts" / "panorama"
CATEGORIAS = [1605]          # Panorama das vagas (filha de 1604, Trabalho temporário nos EUA)
TAGS = [1608, 1609]          # H-2A, H-2B
MAX_DIAS_FEED = 3            # feed mais velho que isso = algo quebrou no workflow diário

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]

ESTADOS = {
    "AL": "Alabama", "AK": "Alasca", "AZ": "Arizona", "AR": "Arkansas", "CA": "Califórnia",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Flórida", "GA": "Geórgia",
    "HI": "Havaí", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Luisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "Nova Hampshire", "NJ": "Nova Jersey",
    "NM": "Novo México", "NY": "Nova York", "NC": "Carolina do Norte", "ND": "Dakota do Norte",
    "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pensilvânia", "RI": "Rhode Island",
    "SC": "Carolina do Sul", "SD": "Dakota do Sul", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virgínia", "WA": "Washington",
    "WV": "Virgínia Ocidental", "WI": "Wisconsin", "WY": "Wyoming", "PR": "Porto Rico",
    "DC": "Distrito de Colúmbia", "GU": "Guam", "VI": "Ilhas Virgens", "MP": "Ilhas Marianas",
}

# Nomes em português para as ocupações (SOC) mais comuns; as outras aparecem só em inglês.
FUNCOES = {
    "Farmworkers and Laborers, Crop, Nursery, and Greenhouse": "Trabalhador rural de lavoura, viveiro e estufa",
    "Agricultural Equipment Operators": "Operador de máquina agrícola",
    "Farmworkers, Farm, Ranch, and Aquacultural Animals": "Trabalhador de criação de animais (fazenda, rancho, aquicultura)",
    "Heavy and Tractor-Trailer Truck Drivers": "Motorista de caminhão pesado/carreta",
    "Light Truck Drivers": "Motorista de caminhão leve",
    "Shuttle Drivers and Chauffeurs": "Motorista de transporte de pessoal",
    "Maintenance and Repair Workers, General": "Trabalhador de manutenção geral",
    "Construction Laborers": "Ajudante de construção",
    "Packers and Packagers, Hand": "Embalador manual",
    "Farm Equipment Mechanics and Service Technicians": "Mecânico de máquinas agrícolas",
    "First-Line Supervisors of Farming, Fishing, and Forestry Workers": "Supervisor de equipe agrícola",
    "Helpers--Installation, Maintenance, and Repair Workers": "Ajudante de instalação e manutenção",
    "Tree Trimmers and Pruners": "Podador de árvores",
    "Graders and Sorters, Agricultural Products": "Classificador de produtos agrícolas",
    "Landscaping and Groundskeeping Workers": "Paisagismo e manutenção de áreas verdes",
    "Amusement and Recreation Attendants": "Atendente de parque e recreação",
    "Maids and Housekeeping Cleaners": "Camareira / arrumação",
    "Forest and Conservation Workers": "Trabalhador florestal",
    "Fast Food and Counter Workers": "Atendente de lanchonete e balcão",
    "Janitors and Cleaners, Except Maids and Housekeeping Cleaners": "Faxineiro / zelador",
    "Cooks, All Other": "Cozinheiro (outros)",
    "Cooks, Restaurant": "Cozinheiro de restaurante",
    "Cooks, Fast Food": "Cozinheiro de lanchonete",
    "Meat, Poultry, and Fish Cutters and Trimmers": "Cortador de carne, frango e peixe",
    "Waiters and Waitresses": "Garçom / garçonete",
    "Animal Caretakers": "Tratador de animais",
    "Food Preparation Workers": "Auxiliar de cozinha",
    "Dishwashers": "Lavador de pratos",
    "Laborers and Freight, Stock, and Material Movers, Hand": "Carregador / movimentação de carga",
    "Hotel, Motel, and Resort Desk Clerks": "Recepcionista de hotel",
    "Lifeguards, Ski Patrol, and Other Recreational Protective Service Workers": "Salva-vidas e segurança recreativa",
    "Carpenters": "Carpinteiro",
    "Cement Masons and Concrete Finishers": "Pedreiro de concreto",
    "Fishing and Hunting Workers": "Pescador / caça",
    "Seafood processing": "Processamento de pescados",
}


def baixar(url):
    req = urllib.request.Request(url, headers={"User-Agent": "vagas-h2-panorama/0.1", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def n(x):
    return f"{x:,.0f}".replace(",", ".")


def usd(x):
    return f"US$ {x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def pct(a, b):
    return f"{100 * a / b:.0f}%".replace(".", ",") if b else "—"


def var(atual, antes, dinheiro=False):
    """Texto da variação em relação à semana anterior."""
    if antes is None:
        return "—"
    d = atual - antes
    if dinheiro:
        if abs(d) < 0.005:
            return "igual"
        return ("+" if d > 0 else "−") + usd(abs(d))
    if d == 0:
        return "igual"
    rel = f" ({'+' if d > 0 else '−'}{abs(100 * d / antes):.0f}%)".replace(".", ",") if antes else ""
    return ("+" if d > 0 else "−") + n(abs(d)) + rel


def resumir(dados):
    jobs, meta = dados["jobs"], dados["meta"]
    r = {"feedDate": meta["feedDate"], "builtAt": meta["builtAt"], "vistos": {}}
    hoje = dt.date.fromisoformat(meta["feedDate"])
    for v in ("H-2A", "H-2B"):
        j = [x for x in jobs if x["visa"] == v]
        trab = sum(x["workers"] or 0 for x in j)
        hora = sorted(x["wage"] for x in j if x["per"] == "Hour" and x["wage"] and not x["wageSuspect"])
        est = collections.Counter()
        fun = collections.Counter()
        mes = collections.Counter()
        for x in j:
            w = x["workers"] or 0
            est[x["state"] or "?"] += w
            fun[x["occ"] or "(sem classificação no formulário)"] += w
            if x["start"]:
                mes[x["start"][:7]] += w
        prox = []
        a, m = hoje.year, hoje.month
        for _ in range(3):
            chave = f"{a}-{m:02d}"
            prox.append([chave, mes.get(chave, 0)])
            a, m = (a + 1, 1) if m == 12 else (a, m + 1)
        exp = collections.Counter()
        for x in j:
            e = x["exp"] or 0
            exp["0" if e == 0 else "1" if e == 1 else "2-3" if e <= 3 else "4-6" if e <= 6 else "7+"] += 1
        q = quantiles(hora, n=10) if len(hora) >= 10 else None
        r["vistos"][v] = {
            "ordens": len(j),
            "trabalhadores": trab,
            "salario_mediano": round(median(hora), 2) if hora else None,
            "salario_p10": round(q[0], 2) if q else None,
            "salario_p90": round(q[-1], 2) if q else None,
            "com_salario_h2a_separado": sum(1 for x in j if x.get("wageH2a")),
            "estados": est.most_common(10),
            "funcoes": fun.most_common(10),
            "inicio_proximos_meses": prox,
            "experiencia": dict(exp),
        }
    return r


def anterior(data):
    arqs = sorted(p for p in PASTA.glob("*.json") if p.stem < data)
    return json.loads(arqs[-1].read_text(encoding="utf-8")) if arqs else None


def nome_mes(chave):
    a, m = chave.split("-")
    return f"{MESES[int(m) - 1]}/{a}"


def montar_post(r, ant):
    data = dt.date.fromisoformat(r["feedDate"])
    dbr = data.strftime("%d/%m/%Y")
    A, B = r["vistos"]["H-2A"], r["vistos"]["H-2B"]
    pa = ant["vistos"]["H-2A"] if ant else {}
    pb = ant["vistos"]["H-2B"] if ant else {}
    titulo = f"Vagas H-2A e H-2B nos EUA: panorama da semana ({dbr})"
    resumo = (f"{n(A['ordens'] + B['ordens'])} ordens de trabalho abertas no Departamento do Trabalho dos EUA, "
              f"pedindo {n(A['trabalhadores'] + B['trabalhadores'])} trabalhadores. Onde estão, que funções, quando começam e quanto pagam.")
    L = []
    L += ["---",
          f"titulo: {titulo}",
          f"slug: panorama-vagas-h2-{r['feedDate']}",
          f"categorias: {','.join(map(str, CATEGORIAS))}",
          f"tags: {','.join(map(str, TAGS))}",
          f"resumo: {resumo}",
          "---", ""]
    L += [f"Este é o retrato das vagas de trabalho temporário nos EUA no feed oficial do Departamento do Trabalho (DOL) de **{dbr}**. "
          "Os números saem direto dos dados públicos, sem estimativa. Cada **ordem** é o pedido de um empregador e pode ser para vários trabalhadores.", ""]
    L += ["## Os números da semana", "",
          "| | H-2A (agrícola) | H-2B (não agrícola) |", "|---|---:|---:|",
          f"| Ordens de trabalho | {n(A['ordens'])} | {n(B['ordens'])} |",
          f"| Trabalhadores pedidos | {n(A['trabalhadores'])} | {n(B['trabalhadores'])} |"]
    if ant:
        L += [f"| Ordens: variação na semana | {var(A['ordens'], pa.get('ordens'))} | {var(B['ordens'], pb.get('ordens'))} |",
              f"| Trabalhadores: variação na semana | {var(A['trabalhadores'], pa.get('trabalhadores'))} | {var(B['trabalhadores'], pb.get('trabalhadores'))} |"]
    L += [""]
    if not ant:
        L += ["*Primeira edição: a comparação com a semana anterior começa no próximo panorama.*", ""]

    if A["salario_mediano"]:
        L += ["## Quanto paga o H-2A", "",
              f"Metade das vagas H-2A com salário por hora paga até **{usd(A['salario_mediano'])}/h**"
              + (f" ({var(A['salario_mediano'], pa.get('salario_mediano'), True)} em relação à semana anterior)" if ant and pa.get("salario_mediano") else "")
              + "."]
        if A["salario_p10"]:
            L += [f"De cada 10 vagas, 8 ficam entre {usd(A['salario_p10'])} e {usd(A['salario_p90'])}/h."]
        L += ["",
              f"Atenção: {n(A['com_salario_h2a_separado'])} ordens informam um salário **só para trabalhadores H-2A**, em geral menor que o anunciado. "
              "No buscador, essas vagas aparecem com aviso. O trabalho agrícola não tem hora extra obrigatória pela lei federal; só alguns estados exigem.", ""]

    for v, d, rot in (("H-2A", A, "agrícolas"), ("H-2B", B, "não agrícolas")):
        L += [f"## Onde estão as vagas {v}", "", "| Estado | Trabalhadores pedidos |", "|---|---:|"]
        L += [f"| {ESTADOS.get(uf, uf)} ({uf}) | {n(w)} |" for uf, w in d["estados"]]
        L += ["", f"## Funções {rot} que mais pedem gente ({v})", "", "| Função (nome no formulário do DOL) | Trabalhadores |", "|---|---:|"]
        L += [f"| {FUNCOES[f] + ' <br>*' + f + '*' if f in FUNCOES else f} | {n(w)} |" for f, w in d["funcoes"]]
        L += [""]
        sem = dict(d["funcoes"]).get("(sem classificação no formulário)", 0)
        if sem and d["trabalhadores"] and sem / d["trabalhadores"] >= 0.1:
            L += [f"{pct(sem, d['trabalhadores'])} dos trabalhadores {v} pedidos vêm de ordens sem o código de ocupação preenchido. "
                  "Para achar essas vagas, use a busca por palavra no buscador (ex.: *tractor*, *harvest*, *greenhouse*).", ""]

    L += ["## Quando começam", "", "Trabalhadores pedidos por mês de início, nos próximos três meses:", "",
          "| Mês | H-2A | H-2B |", "|---|---:|---:|"]
    for (k, wa), (_, wb) in zip(A["inicio_proximos_meses"], B["inicio_proximos_meses"]):
        L += [f"| {nome_mes(k)} | {n(wa)} | {n(wb)} |"]
    L += ["", "O empregador registra a ordem H-2A cerca de dois meses antes do início, e é nessa janela que ele recruta. Por isso, as vagas desta tabela já estão em período de candidatura.", ""]

    e, tot = A["experiencia"], A["ordens"]
    L += ["## Quanta experiência o H-2A pede", "", "| Experiência mínima | Ordens | Parcela |", "|---|---:|---:|"]
    for k, rot in (("0", "Nenhuma"), ("1", "1 mês"), ("2-3", "2 a 3 meses"), ("4-6", "4 a 6 meses"), ("7+", "mais de 6 meses")):
        L += [f"| {rot} | {n(e.get(k, 0))} | {pct(e.get(k, 0), tot)} |"]
    L += ["", "O requisito de experiência vale igual para americanos e estrangeiros. Candidatar-se sem a experiência pedida, ou exagerá-la no currículo, pode levar à recusa ou, se o empregador perceber depois, à demissão.", ""]

    L += ["## Como usar estes dados", "",
          f"- **Buscar as vagas:** todas as ordens deste panorama estão em [{SITE.removeprefix('https://')}]({SITE}), com busca por função ou palavra-chave e filtros por estado, experiência e salário. É gratuito e não pede cadastro.",
          "- **Fonte:** feeds públicos do [SeasonalJobs.dol.gov](https://seasonaljobs.dol.gov/feeds), do Departamento do Trabalho dos EUA, atualizados todo dia.",
          "- **Ninguém pode cobrar de você para conseguir a vaga.** Nos programas H-2A e H-2B, é proibido cobrar taxa de recrutamento do trabalhador. Desconfie de quem promete vaga ou visto em troca de pagamento.",
          "- Este site não vende vaga, visto nem candidatura, e não recebe de empregador ou recrutador.", ""]
    return titulo, "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", help="usar um jobs.json local em vez de baixar do site")
    a = ap.parse_args()
    dados = json.loads(Path(a.local).read_text(encoding="utf-8")) if a.local else baixar(URL)
    r = resumir(dados)
    idade = (dt.date.today() - dt.date.fromisoformat(r["feedDate"])).days
    if not a.local and idade > MAX_DIAS_FEED:
        sys.exit(f"feed de {r['feedDate']} tem {idade} dias; o workflow diário pode ter falhado")
    PASTA.mkdir(parents=True, exist_ok=True)
    ant = anterior(r["feedDate"])
    titulo, texto = montar_post(r, ant)
    (PASTA / f"{r['feedDate']}.md").write_text(texto, encoding="utf-8")
    (PASTA / f"{r['feedDate']}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"gerado: posts/panorama/{r['feedDate']}.md ({titulo})")
    print(f"comparado com: {ant['feedDate'] if ant else 'nada (primeira edição)'}")
    gh = __import__("os").environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a") as f:
            f.write(f"data={r['feedDate']}\ncomparado={ant['feedDate'] if ant else ''}\n")


if __name__ == "__main__":
    main()
