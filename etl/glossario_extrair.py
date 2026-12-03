#!/usr/bin/env python3
"""Camada determinística do glossário (sem IA).

Lê o texto completo de `jobDuties` das ordens H-2A de uma função, conta as expressões
mais frequentes (1 a 3 palavras) e grava glossarios/<funcao>/termos.json com um exemplo
real de frase para cada termo. Esse arquivo é a entrada da camada de IA.

Uso:
  python etl/glossario_extrair.py --funcao operador-maquina-agricola
  python etl/glossario_extrair.py --funcao operador-maquina-agricola --local jo.zip
  python etl/glossario_extrair.py --funcao operador-maquina-agricola --jobs-json public/data/jobs.json  # teste offline (texto cortado em 600 caracteres)
"""
import argparse, datetime as dt, json, re, sys
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_data import clean, fetch_zip, read_zip  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "glossarios"

# Uma entrada por função. Casa pelo socTitle OU por palavra-chave no título da vaga.
FUNCOES = {
    "operador-maquina-agricola": {
        "nome": "Operador de máquina agrícola",
        "soc": ["Agricultural Equipment Operators"],
        "titulo": r"equipment operator|machine operator|tractor|combine|harvester operator|sprayer",
    },
}

STOP = set("""
a an the and or but nor of to in on at by for with from into onto over under as is are be been being
was were will would shall should may might must can could do does did done have has had having
this that these those such other others any all each every some no not only also than then there
their them they it its he she his her we our you your who whom which what when where while
etc e g i ie eg per via up out off about above below between during before after again further
same so too very just both own more most less least few many much well including include includes
""".split())

# Palavras de formulário que aparecem em quase toda ordem e não ensinam nada da função.
BOILERPLATE = set("""
employer employers employee employees worker workers job jobs duties duty position positions
required requires require requirement requirements may must able ability perform performs performing
work works working worked task tasks various other assigned assign related similar
hour hours day days week weeks month months year years time times
applicant applicants experience experienced qualified training trained
limited using used include varying
""".split())

# Não podem abrir nem fechar uma expressão ("equipment used", "used in agricultural").
EDGE = {"used", "using", "include", "limited", "varying"}

TOKEN_RE = re.compile(r"[a-z]+(?:[-'][a-z]+)*")
SENT_RE = re.compile(r"(?<=[.;!?])\s+|\s*[•\n]\s*")


PUNCT_RE = re.compile(r"[,.;:()/!?•\n\"]+")


def segments(text):
    """Quebra na pontuação para não juntar palavras de itens diferentes ("plant, cultivate")."""
    return [TOKEN_RE.findall(seg.lower()) for seg in PUNCT_RE.split(text)]


def valid(gram):
    if gram[0] in STOP or gram[-1] in STOP or gram[0] in EDGE or gram[-1] in EDGE:
        return False
    if len(gram) == 1:
        w = gram[0]
        return len(w) >= 4 and w not in BOILERPLATE
    return not all(w in BOILERPLATE or w in STOP for w in gram)


def ngrams(toks, nmax=3):
    for n in range(1, nmax + 1):
        for i in range(len(toks) - n + 1):
            g = tuple(toks[i : i + n])
            if valid(g):
                yield g


def load_orders(a):
    """Devolve (lista de ordens {id, employer, title, occ, duties}, data do feed)."""
    if a.jobs_json:
        data = json.loads(Path(a.jobs_json).read_text(encoding="utf-8"))
        rows = [
            {"id": j["id"], "employer": j["employer"], "title": j["title"], "occ": j["occ"], "duties": j["duties"]}
            for j in data["jobs"] if j["visa"] == "H-2A"
        ]
        return rows, data["meta"]["feedDate"]

    if a.local:
        raw = read_zip(Path(a.local).read_bytes())
        feed = re.search(r"\d{4}-\d{2}-\d{2}", a.local)
        feed = feed.group(0) if feed else None
    else:
        today = dt.datetime.now(ZoneInfo("America/New_York")).date()
        for i in range(4):
            feed = (today - dt.timedelta(days=i)).isoformat()
            try:
                raw = read_zip(fetch_zip("jo", feed))
                break
            except Exception as e:  # noqa: BLE001
                print(f"feed {feed} indisponível: {e}", file=sys.stderr)
        else:
            sys.exit("nenhum feed disponível")

    rows = [
        {
            "id": r.get("caseNumber"),
            "employer": clean(r.get("empTradeName")) or clean(r.get("empBusinessName")),
            "title": clean(r.get("jobTitle")),
            "occ": clean(r.get("socTitle")),
            "duties": re.sub(r"\s+", " ", clean(r.get("jobDuties")) or ""),
        }
        for r in raw
    ]
    return rows, feed


def matches(order, cfg):
    if order["occ"] in cfg["soc"]:
        return True
    return bool(order["title"] and re.search(cfg["titulo"], order["title"], re.I))


def best_example(gram, sentences):
    """Frase real mais curta (entre 40 e 220 caracteres) que contém o termo."""
    pat = re.compile(r"\b" + r"\W+".join(map(re.escape, gram)) + r"\b", re.I)
    found = [s for s in sentences if 40 <= len(s) <= 220 and not s.endswith("…") and pat.search(s)]
    return min(found, key=len) if found else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--funcao", required=True, choices=sorted(FUNCOES))
    ap.add_argument("--local", help="ZIP do feed 790/790A já baixado")
    ap.add_argument("--jobs-json", help="usa public/data/jobs.json (só para teste: texto cortado)")
    ap.add_argument("--top", type=int, default=80)
    ap.add_argument("--min-ordens", type=int, default=5)
    a = ap.parse_args()
    cfg = FUNCOES[a.funcao]

    orders, feed = load_orders(a)
    orders = [o for o in orders if o["duties"] and matches(o, cfg)]
    if not orders:
        sys.exit("nenhuma ordem encontrada para essa função")

    df = Counter()                  # em quantas ordens o termo aparece
    emp = defaultdict(set)          # em quantos empregadores diferentes (reduz o efeito copia-e-cola)
    sentences = []
    for o in orders:
        sentences += [s.strip(" -–•") for s in SENT_RE.split(o["duties"]) if s.strip()]
        grams = {g for seg in segments(o["duties"]) for g in ngrams(seg)}
        for g in grams:
            df[g] += 1
            emp[g].add(o["employer"] or o["id"])

    cand = {g: n for g, n in df.items() if n >= a.min_ordens}
    # Remove termo curto quando quase sempre aparece dentro de um termo mais longo
    # ("self-propelled" some se "self-propelled machinery" cobre 90% das ocorrências).
    drop = set()
    for g, n in cand.items():
        for h, m in cand.items():
            if len(h) > len(g) and m >= 0.9 * n and any(h[i : i + len(g)] == g for i in range(len(h) - len(g) + 1)):
                drop.add(g)
                break
    ranked = sorted((g for g in cand if g not in drop), key=lambda g: (-len(emp[g]), -cand[g], g))[: a.top]

    termos = [
        {
            "termo": " ".join(g),
            "palavras": len(g),
            "ordens": cand[g],
            "empregadores": len(emp[g]),
            "exemplo_real": best_example(g, sentences),
        }
        for g in ranked
    ]
    out = {
        "funcao": a.funcao,
        "nome": cfg["nome"],
        "fonte": "https://seasonaljobs.dol.gov/feeds (790/790A, campo jobDuties)",
        "feed": feed,
        "gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "texto_completo": not a.jobs_json,
        "ordens_analisadas": len(orders),
        "empregadores_distintos": len({o["employer"] or o["id"] for o in orders}),
        "termos": termos,
    }
    dest = OUT / a.funcao
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "termos.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(orders)} ordens, {len(termos)} termos → {dest / 'termos.json'}")
    for t in termos[:25]:
        print(f"  {t['empregadores']:4d} emp  {t['ordens']:4d} ordens  {t['termo']}")


if __name__ == "__main__":
    main()
