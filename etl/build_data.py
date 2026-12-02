#!/usr/bin/env python3
"""Baixa os feeds oficiais do SeasonalJobs.dol.gov e gera public/data/jobs.json (enxuto).

Uso:
  python etl/build_data.py                 # baixa o feed do dia (fuso de Nova York); se não existir, tenta os 3 dias anteriores
  python etl/build_data.py --date 2026-12-01
  python etl/build_data.py --local jo.zip h2b.zip   # usa ZIPs já baixados
"""
import argparse, datetime as dt, io, json, re, sys, urllib.request, zipfile
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

BASE = "https://api.seasonaljobs.dol.gov/datahub-search/sjCaseData/zip/{kind}/{date}"
OUT = Path(__file__).resolve().parent.parent / "public" / "data"
MAX_HOURLY = 100.0  # acima disso é quase certo erro de digitação no formulário
H2A_WAGE_RE = re.compile(r"h-?2a", re.I)


def fetch_zip(kind, date):
    url = BASE.format(kind=kind, date=date)
    req = urllib.request.Request(url, headers={"User-Agent": "trabalho-sazonal-eua/0.1 (+projeto sem fins lucrativos)"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()


def read_zip(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".json"))
        return json.loads(z.read(name))


def iso(d):
    """'08-Feb-2027' -> '2027-02-08'"""
    if not d:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(d[:11], fmt).date().isoformat()
        except ValueError:
            pass
    return None


def clean(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip()
        if v.upper() in ("", "N/A", "NA", "NONE", "NULL"):
            return None
    return v


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def phone(v):
    v = clean(v)
    if not v:
        return None
    digits = re.sub(r"\D", "", v)
    if len(digits) == 10:
        digits = "1" + digits
    return digits if len(digits) >= 11 else None


def short(text, n):
    text = re.sub(r"\s+", " ", clean(text) or "")
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


def h2a_wage(r):
    """Algumas ordens publicam um salário separado (geralmente menor) só para trabalhadores H-2A."""
    for x in r.get("cropsAndActivities") or []:
        if H2A_WAGE_RE.search(x.get("addmaCropActivity") or "") and (x.get("addmaPayPer") or "").lower() == "hour":
            w = num(x.get("addmaWageOffer"))
            if w:
                return w
    return None


def from_jo(r):
    wage, per = num(r.get("jobWageOffer")), clean(r.get("jobWagePer"))
    case = r["caseNumber"]
    return {
        "id": case,
        "visa": "H-2A",
        "flag": case.replace("JO-A-", "H-", 1) if case.startswith("JO-A-") else None,
        "title": short(r.get("jobTitle"), 120),
        "occ": clean(r.get("socTitle")),
        "employer": clean(r.get("empTradeName")) or clean(r.get("empBusinessName")),
        "city": clean(r.get("jobCity")),
        "state": clean(r.get("jobState")),
        "workers": int(r.get("jobWrksNeeded") or 0),
        "start": iso(r.get("jobBeginDate")),
        "end": iso(r.get("jobEndDate")),
        "hours": num(r.get("jobHoursTotal")),
        "wage": wage,
        "per": per,
        "wageH2a": h2a_wage(r),
        "wageSuspect": bool(per == "Hour" and wage and wage > MAX_HOURLY),
        "exp": int(r.get("jobMinexpmonths") or 0),
        "edu": clean(r.get("jobMinedu")),
        "driver": bool(r.get("jobIsDriver")),
        "drug": bool(r.get("jobIsDrugScreen")),
        "lift": num(r.get("jobLiftingWeight")),
        "meals": bool(r.get("isMealProvision")),
        "housing": clean(r.get("housingType")),
        "accepted": (clean(r.get("dateAcceptanceLtrIssued")) or "")[:10] or None,
        "email": clean(r.get("recApplyEmail")),
        "phone": phone(r.get("recApplyPhone")),
        "url": clean(r.get("recApplyUrl")),
        "duties": short(r.get("jobDuties"), 600),
    }


def from_h2b(r):
    wage, per = num(r.get("wageFrom")), clean(r.get("wagePer"))
    return {
        "id": r["caseNumber"],
        "visa": "H-2B",
        "flag": r["caseNumber"],
        "title": short(r.get("tempneedJobtitle"), 120),
        "occ": clean(r.get("tempneedSocTitle")),
        "employer": clean(r.get("empTradeName")) or clean(r.get("empBusinessName")),
        "city": clean(r.get("jobCity")),
        "state": clean(r.get("jobState")),
        "workers": int(r.get("tempneedWkrPos") or 0),
        "start": iso(r.get("tempneedStart")),
        "end": iso(r.get("tempneedEnd")),
        "hours": num(r.get("jobHoursTotal")),
        "wage": wage,
        "per": per,
        "wageH2a": None,
        "wageSuspect": bool(per == "Hour" and wage and wage > MAX_HOURLY),
        "exp": int(r.get("jobMinexpmonths") or 0),
        "edu": clean(r.get("jobMinedu")),
        "driver": False,
        "drug": False,
        "lift": None,
        "meals": False,
        "housing": "Oferecido pelo empregador" if r.get("recIsLodging") else None,
        "accepted": (clean(r.get("dateAcceptanceLtrIssued")) or "")[:10] or None,
        "email": clean(r.get("recApplyEmail")),
        "phone": phone(r.get("recApplyPhone")),
        "url": clean(r.get("recApplyUrl")),
        "duties": short(r.get("jobDuties"), 600),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--local", nargs=2, metavar=("JO_ZIP", "H2B_ZIP"))
    a = ap.parse_args()

    if a.local:
        jo, h2b = (read_zip(Path(p).read_bytes()) for p in a.local)
        feed_date = a.date or re.search(r"\d{4}-\d{2}-\d{2}", a.local[0]).group(0)
    else:
        today = dt.datetime.now(ZoneInfo("America/New_York")).date()
        dates = [a.date] if a.date else [(today - dt.timedelta(days=i)).isoformat() for i in range(4)]
        for d in dates:
            try:
                jo, h2b = read_zip(fetch_zip("jo", d)), read_zip(fetch_zip("h2b", d))
                feed_date = d
                break
            except Exception as e:  # noqa: BLE001
                print(f"feed {d} indisponível: {e}", file=sys.stderr)
        else:
            sys.exit("nenhum feed disponível")

    today = dt.date.today().isoformat()
    jobs = [from_jo(r) for r in jo] + [from_h2b(r) for r in h2b]
    jobs = [j for j in jobs if (j["end"] or "9999") >= today]
    jobs.sort(key=lambda j: (j["start"] or "9999", j["state"] or ""))

    hourly = [j["wage"] for j in jobs if j["visa"] == "H-2A" and j["per"] == "Hour" and j["wage"] and not j["wageSuspect"]]
    meta = {
        "feedDate": feed_date,
        "builtAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "source": "https://seasonaljobs.dol.gov/feeds",
        "counts": {v: sum(1 for j in jobs if j["visa"] == v) for v in ("H-2A", "H-2B")},
        "workers": {v: sum(j["workers"] for j in jobs if j["visa"] == v) for v in ("H-2A", "H-2B")},
        "h2aMedianWage": round(median(hourly), 2) if hourly else None,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "jobs.json").write_text(json.dumps({"meta": meta, "jobs": jobs}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
