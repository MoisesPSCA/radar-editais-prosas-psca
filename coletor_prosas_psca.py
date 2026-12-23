import json
import os
import re
import sys
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode, urlparse, parse_qs, urlunparse
from playwright.sync_api import sync_playwright

URL_PROSAS = "https://prosas.com.br/editais"
ARQUIVO_SAIDA = "editais_prosas.json"
MAX_EDITAIS = 600
MAX_PAGINAS = 30  # 30 páginas x 20 editais = 600 editais

HEADERS_PROIBIDOS = {
    "host", "content-length", "connection", "origin", "referer",
    "accept-encoding", "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest",
}

MAPA_AREAS = {
    "cultura": "Cultura e Artes",
    "arte": "Cultura e Artes",
    "música": "Cultura e Artes",
    "musica": "Cultura e Artes",
    "audiovisual": "Cultura e Artes",
    "patrimônio": "Cultura e Artes",
    "patrimonio": "Cultura e Artes",
    "literatura": "Cultura e Artes",
    "teatro": "Cultura e Artes",
    "dança": "Cultura e Artes",
    "danca": "Cultura e Artes",
    "educa": "Educação",
    "ensino": "Educação",
    "pesquisa": "Educação",
    "ambiente": "Meio Ambiente",
    "sustentab": "Meio Ambiente",
    "clima": "Meio Ambiente",
    "ecolog": "Meio Ambiente",
    "esporte": "Esporte",
    "lazer": "Esporte",
    "inova": "Inovação e Tecnologia",
    "tecnolog": "Inovação e Tecnologia",
    "ciência": "Inovação e Tecnologia",
    "ciencia": "Inovação e Tecnologia",
    "startup": "Inovação e Tecnologia",
    "empreendedor": "Inovação e Tecnologia",
    "saúde": "Saúde",
    "saude": "Saúde",
}

ESTADOS_NORDESTE = {"AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"}
ESTADOS_SUL = {"PR", "RS", "SC"}
ESTADOS_NORTE = {"AC", "AM", "AP", "PA", "RO", "RR", "TO"}


def classificar_area(texto: str) -> str:
    t = (texto or "").lower()
    for chave, area in MAPA_AREAS.items():
        if chave in t:
            return area
    return "Assistência Social e Direitos Humanos"


def normalizar_data(valor) -> str:
    if not valor:
        return ""
    s = str(valor).strip()
    m_iso = re.search(r"(\d{4}-\d{2}-\d{2})", s)
    if m_iso:
        return m_iso.group(1)
    m_br = re.search(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m_br:
        return f"{m_br.group(3)}-{m_br.group(2)}-{m_br.group(1)}"
    return ""


def limpar_numero(valor) -> float:
    if isinstance(valor, (int, float)):
        return float(valor)
    if not valor:
        return 0.0
    s = re.sub(r"[^\d,\.]", "", str(valor))
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def limpar_html(texto) -> str:
    if not texto:
        return ""
    limpo = re.sub(r"<[^>]+>", " ", str(texto))
    return re.sub(r"\s+", " ", limpo).strip()


def normalizar_perfis(attrs: dict, texto_geral: str) -> list:
    perfis = []

    def adicionar(p):
        if p and p not in perfis:
            perfis.append(p)

    # 1. Verifica campos booleanos típicos da PROSAS (ex: aceita_pf, permite_mei...)
    for k, v in attrs.items():
        kl = k.lower()
        if v is True or str(v).lower() in ("sim", "true", "1"):
            if "fisica" in kl or "pf" in kl or "individu" in kl:
                adicionar("Pessoa Física")
            if "mei" in kl:
                adicionar("MEI")
            if "osc" in kl or "ong" in kl or "sem_fins" in kl or "social" in kl:
                adicionar("OSC / ONG")
            if "empresa" in kl or "juridica" in kl or "pj" in kl or "com_fins" in kl:
                adicionar("Empresa")
            if "coletivo" in kl or "grupo" in kl:
                adicionar("Coletivos")
            if "public" in kl or "prefeitura" in kl or "governo" in kl:
                adicionar("Órgão Público")

    # 2. Verifica campos de lista ou texto (quem_pode, proponentes, elegiveis, etc.)
    brutos = []
    for chave in (
        "quem_pode", "quemPode", "proponentes", "tipos_proponente", "tipo_proponente",
        "tipo_empreendedores", "empreendedores", "publico_alvo", "elegibilidade", "perfis"
    ):
        val = attrs.get(chave)
        if isinstance(val, list):
            for item in val:
                brutos.append(item.get("nome", item) if isinstance(item, dict) else str(item))
        elif isinstance(val, str) and val.strip():
            brutos.extend(re.split(r"[;|,]", val))

    for b in brutos:
        bl = str(b).lower().strip()
        if not bl:
            continue
        if "física" in bl or "fisica" in bl or bl == "pf":
            adicionar("Pessoa Física")
        elif "mei" in bl or "microempreendedor" in bl:
            adicionar("MEI")
        elif "osc" in bl or "ong" in bl or "sem fins" in bl or "associa" in bl or "instituto" in bl or "funda" in bl:
            adicionar("OSC / ONG")
        elif "empresa" in bl or "jurídica" in bl or "juridica" in bl or "com fins" in bl or bl == "pj":
            adicionar("Empresa")
        elif "coletivo" in bl or "grupo" in bl:
            adicionar("Coletivos")
        elif "público" in bl or "publico" in bl or "prefeitura" in bl or "município" in bl:
            adicionar("Órgão Público")
        elif len(bl) <= 35:
            adicionar(str(b).strip())

    # 3. Fallback leve pelo texto geral caso a API não detalhe os perfis
    if not perfis:
        tl = (texto_geral or "").lower()
        if "pessoa física" in tl or "pessoas físicas" in tl:
            adicionar("Pessoa Física")
        if "mei" in re.findall(r"\bmei\b", tl):
            adicionar("MEI")
        if "osc" in re.findall(r"\bosc\b", tl) or "ong" in re.findall(r"\bong\b", tl) or "sem fins lucrativos" in tl:
            adicionar("OSC / ONG")
        if "empresa" in tl or "pessoa jurídica" in tl:
            adicionar("Empresa")

    return perfis or ["Consultar Edital"]


def normalizar_abrangencia(attrs: dict, texto_geral: str) -> str:
    if attrs.get("nacional") is True or attrs.get("todo_brasil") is True:
        return "Nacional"

    cand = (
        attrs.get("abrangencia")
        or attrs.get("estado")
        or attrs.get("uf")
        or attrs.get("estados")
        or attrs.get("ufs")
        or attrs.get("regiao")
        or attrs.get("local_atuacao")
        or ""
    )
    if isinstance(cand, list):
        cand_str = ", ".join(
            str(x.get("sigla") or x.get("uf") or x.get("nome") or x)
            if isinstance(x, dict) else str(x)
            for x in cand
        )
    elif isinstance(cand, dict):
        cand_str = str(cand.get("sigla") or cand.get("uf") or cand.get("nome") or "")
    else:
        cand_str = str(cand)

    s = cand_str.strip()
    sl = s.lower()
    if not s or "nacional" in sl or "brasil" in sl or "todo" in sl:
        for uf in ("MG", "SP", "RJ"):
            if re.search(rf"\b{uf}\b", texto_geral):
                return uf
        return "Nacional"

    for uf in ("MG", "SP", "RJ"):
        if re.search(rf"\b{uf}\b", s.upper()):
            return uf
    if "minas gerais" in sl or "belo horizonte" in sl:
        return "MG"
    if "são paulo" in sl or "sao paulo" in sl:
        return "SP"
    if "rio de janeiro" in sl:
        return "RJ"

    ufs_encontradas = set(re.findall(r"\b([A-Z]{2})\b", s.upper()))
    if len(ufs_encontradas) >= 4:
        return "Nacional"
    if ufs_encontradas and ufs_encontradas.issubset(ESTADOS_NORDESTE):
        return "Nordeste"
    if ufs_encontradas and ufs_encontradas.issubset(ESTADOS_SUL):
        return "Sul"
    if ufs_encontradas and ufs_encontradas.issubset(ESTADOS_NORTE):
        return "Norte"
    if "nordeste" in sl:
        return "Nordeste"
    if "sul" in sl:
        return "Sul"
    if "norte" in sl:
        return "Norte"

    return s[:30] or "Nacional"


def resolver_relacionamento(rels: dict, included_map: dict, chaves_possiveis: tuple) -> list:
    resultados = []
    for k, v in (rels or {}).items():
        kl = k.lower()
        if not any(c in kl for c in chaves_possiveis):
            continue
        data = v.get("data") if isinstance(v, dict) else None
        if isinstance(data, dict):
            data = [data]
        if isinstance(data, list):
            for ref in data:
                if not isinstance(ref, dict):
                    continue
                rtype = str(ref.get("type", "")).lower()
                rid = str(ref.get("id", ""))
                alvo = included_map.get((rtype, rid)) or included_map.get(("*", rid))
                if alvo:
                    resultados.append(alvo)
    return resultados


def processar_payload_prosas(payload, coletados: dict, log_schema: bool = False) -> int:
    if not isinstance(payload, dict):
        return 0

    items = payload.get("data")
    if not isinstance(items, list):
        for alt in ("oportunidades", "editais", "results", "items"):
            if isinstance(payload.get(alt), list):
                items = payload[alt]
                break
    if not isinstance(items, list):
        return 0

    included_map = {}
    for inc in payload.get("included") or []:
        if not isinstance(inc, dict):
            continue
        itype = str(inc.get("type", "")).lower()
        iid = str(inc.get("id", ""))
        iattrs = inc.get("attributes") if isinstance(inc.get("attributes"), dict) else inc
        if iid:
            included_map[(itype, iid)] = iattrs
            included_map[("*", iid)] = iattrs

    if log_schema and items:
        primeiro = items[0]
        attrs0 = primeiro.get("attributes") if isinstance(primeiro.get("attributes"), dict) else primeiro
        print("Campos encontrados no 1º edital (attributes):", list(attrs0.keys())[:25])
        if isinstance(primeiro.get("relationships"), dict):
            print("Relacionamentos encontrados:", list(primeiro["relationships"].keys()))

    novos = 0
    for item in items:
        if not isinstance(item, dict):
            continue

        attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else item
        rels = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}

        eid = str(item.get("id") or attrs.get("id") or attrs.get("slug") or "")

        nome = (
            attrs.get("nome_edital")
            or attrs.get("nome")
            or attrs.get("titulo")
            or attrs.get("name")
            or attrs.get("title")
            or ""
        )
        nome = limpar_html(nome)
        if not nome:
            continue
        if not eid:
            eid = re.sub(r"[^a-z0-9]", "", nome.lower())[:32]

        # Resolve áreas de interesse via included ou attributes
        areas_objs = resolver_relacionamento(rels, included_map, ("area", "tema", "ods"))
        areas_nomes = [
            str(a.get("nome") or a.get("titulo") or a.get("name") or "")
            for a in areas_objs
        ]
        for k_area in ("area", "areas", "area_interesse", "areas_interesse", "area_interesses"):
            va = attrs.get(k_area)
            if isinstance(va, list):
                areas_nomes.extend(str(x.get("nome", x) if isinstance(x, dict) else x) for x in va)
            elif isinstance(va, str):
                areas_nomes.append(va)
        areas_txt = " ".join(x for x in areas_nomes if x)

        # Resolve financiador / incentivador via included ou attributes
        inc_objs = resolver_relacionamento(rels, included_map, ("incentivador", "patrocinador", "financiador", "organizacao"))
        financiadora = ""
        if inc_objs:
            financiadora = str(
                inc_objs[0].get("nome")
                or inc_objs[0].get("nome_fantasia")
                or inc_objs[0].get("razao_social")
                or inc_objs[0].get("name")
                or ""
            ).strip()
        if not financiadora:
            for k_fin in (
                "nome_empresa", "nome_incentivador", "incentivador",
                "patrocinador", "financiadora", "financiador", "instituicao"
            ):
                vf = attrs.get(k_fin)
                if isinstance(vf, dict):
                    financiadora = str(vf.get("nome") or vf.get("name") or "").strip()
                elif isinstance(vf, str) and vf.strip():
                    financiadora = vf.strip
