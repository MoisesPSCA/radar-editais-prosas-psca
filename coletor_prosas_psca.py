import time
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode, urlparse, parse_qs, urlunparse
from playwright.sync_api import sync_playwright

URL_PROSAS = "https://prosas.com.br/editais"
ARQUIVO_SAIDA = "editais_prosas.json"
MAX_EDITAIS = 600
MAX_PAGINAS = 30  # 30 páginas x 20 editais = 600 editais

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
        # Verifica se há menção clara de UF única no título/resumo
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

    # Indexa o bloco "included" do padrão JSON:API (area_interesses, incentivador, etc.)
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
            for k_fin in ("nome_incentivador", "incentivador", "patrocinador", "financiadora", "financiador", "instituicao"):
                vf = attrs.get(k_fin)
                if isinstance(vf, dict):
                    financiadora = str(vf.get("nome") or vf.get("name") or "").strip()
                elif isinstance(vf, str) and vf.strip():
                    financiadora = vf.strip()
                if financiadora:
                    break
        if not financiadora:
            financiadora = "PROSAS / Parceiro"

        resumo = limpar_html(
            attrs.get("resumo")
            or attrs.get("descricao")
            or attrs.get("objetivo")
            or attrs.get("sobre")
            or attrs.get("apresentacao")
            or ""
        )[:420]
        if not resumo:
            resumo = "Consulte o regulamento completo na Central de Editais da PROSAS."

        data_inicio = normalizar_data(
            attrs.get("inicio_inscricoes")
            or attrs.get("data_inicio_inscricao")
            or attrs.get("data_inicio")
            or attrs.get("inscricao_inicio")
            or attrs.get("dataInicio")
        )
        data_fim = normalizar_data(
            attrs.get("fim_inscricoes")
            or attrs.get("data_fim_inscricao")
            or attrs.get("data_fim")
            or attrs.get("data_termino")
            or attrs.get("termino_inscricoes")
            or attrs.get("data_encerramento")
            or attrs.get("dataFim")
        )

        flag_sempre = (
            attrs.get("sempre_aberto")
            or attrs.get("inscricao_continua")
            or attrs.get("fluxo_continuo")
            or attrs.get("sempreAberto")
        )
        sempre_aberto = (
            flag_sempre is True
            or str(flag_sempre).lower() in ("true", "sim", "1")
            or (not data_fim)
        )

        valor_total = limpar_numero(
            attrs.get("valor_total")
            or attrs.get("valorTotal")
            or attrs.get("orcamento")
            or attrs.get("valor_disponivel")
            or attrs.get("valor")
        )
        valor_projeto = limpar_numero(
            attrs.get("valor_por_projeto")
            or attrs.get("valorProjeto")
            or attrs.get("valor_maximo")
            or attrs.get("valor_maximo_projeto")
            or attrs.get("teto_projeto")
        )

        slug = attrs.get("slug") or ""
        link = attrs.get("url") or attrs.get("link") or attrs.get("url_edital") or ""
        if isinstance(link, str) and link.startswith("/"):
            link = f"https://prosas.com.br{link}"
        if not link:
            if slug and eid and not str(slug).startswith(eid):
                link = f"https://prosas.com.br/editais/{eid}-{slug}"
            elif slug:
                link = f"https://prosas.com.br/editais/{slug}"
            else:
                link = f"https://prosas.com.br/editais/{eid}"

        texto_geral = f"{nome} {resumo} {areas_txt}"
        if eid not in coletados:
            novos += 1

        coletados[eid] = {
            "id": eid,
            "nome": nome,
            "area": classificar_area(f"{areas_txt} {nome} {resumo}"),
            "resumo": resumo,
            "quemPode": normalizar_perfis(attrs, texto_geral),
            "financiadora": financiadora,
            "dataInicio": data_inicio,
            "dataFim": data_fim,
            "sempreAberto": sempre_aberto,
            "valorTotal": valor_total,
            "valorProjeto": valor_projeto,
            "abrangencia": normalizar_abrangencia(attrs, texto_geral),
            "link": link,
        }

    return novos


def montar_url_pagina(url_base: str, numero_pagina: int) -> str:
    parsed = urlparse(url_base)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    qs["page[page]"] = [str(numero_pagina)]
    if "page[size]" not in qs:
        qs["page[size]"] = ["20"]
    nova_query = urlencode(qs, doseq=True)
    return urlunparse(parsed._replace(query=nova_query))

MAX_PAGINAS = 30       # Até 600 editais (30 x 20)
LIMITE_EDITAIS = 600
headers_req = sanitizar_headers(api_headers_originais)

proxima_url = (payload_pag1.get("links") or {}).get("next")
pagina = 2

while pagina <= MAX_PAGINAS and len(editais) < LIMITE_EDITAIS:
    url_alvo = (
        proxima_url.replace("http://", "https://", 1)
        if proxima_url
        else montar_url_pagina(api_url_base, pagina)
    )

    time.sleep(1.0)
    dados_pagina = buscar_pagina_api(context, url_alvo, headers_req)

    # Fallback via clique na paginação da página caso a API bloqueie o GET direto
    if dados_pagina is None:
        print(f"[FALLBACK] Tentando avançar pela interface para a página {pagina}...")
        try:
            btn_next = page.locator("a[rel='next'], button[aria-label*='Próxima'], .pagination .next a").first
            if btn_next.is_visible(timeout=4000):
                with page.expect_response(
                    lambda r: "/editais" in r.url and "application/json" in (r.headers.get("content-type", "")),
                    timeout=20000
                ) as resp_info:
                    btn_next.click()
                dados_pagina = resp_info.value.json()
        except Exception as e_ui:
            print(f"[AVISO] Fallback UI falhou na página {pagina}: {e_ui}")

    if not dados_pagina:
        print(f"[AVISO] Paginação encerrada na página {pagina} com {len(editais)} editais.")
        break

    itens = dados_pagina.get("data", [])
    if not itens:
        break

    # Use aqui a mesma função que você já chama para processar os itens da Página 1
    novos = processar_itens_pagina(dados_pagina)
    editais.extend(novos)
    print(f"Página {pagina}: +{len(novos)} editais (total: {len(editais)})")

    proxima_url = (dados_pagina.get("links") or {}).get("next")
    if len(itens) < 20 and not proxima_url:
        break

    pagina += 1

HEADERS_PROIBIDOS = {
    "host", "content-length", "connection", "origin", "referer",
    "accept-encoding", "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest"
}

def sanitizar_headers(headers_originais: dict | None) -> dict:
    limpos = {"accept": "application/json, text/plain, */*"}
    if not headers_originais:
        return limpos
    for chave, valor in headers_originais.items():
        if chave.lower().startswith(":") or chave.lower() in HEADERS_PROIBIDOS:
            continue
        limpos[chave] = valor
    return limpos

def montar_url_pagina(url_base: str, pagina: int) -> str:
    parsed = urlparse(url_base)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    if "page[number]" in qs:
        qs["page[number]"] = [str(pagina)]
    else:
        qs["page"] = [str(pagina)]
    return urlunparse(("https", parsed.netloc, parsed.path, parsed.params, urlencode(qs, doseq=True), ""))

def buscar_pagina_api(context, url: str, headers: dict, tentativas: int = 3) -> dict | None:
    for tentativa in range(1, tentativas + 1):
        try:
            resp = context.request.get(url, headers=headers, timeout=30000)
            if resp.status == 200:
                return resp.json()
            if resp.status in (429, 500, 502, 503, 504):
                espera = 2 ** tentativa
                print(f"[AVISO] HTTP {resp.status} (tentativa {tentativa}/{tentativas}). Aguardando {espera}s...")
                time.sleep(espera)
                continue
            print(f"[ERRO] HTTP {resp.status} em {url}")
            return None
        except Exception as erro:
            espera = 2 ** tentativa
            print(f"[AVISO] Erro de rede ({tentativa}/{tentativas}): {erro}. Aguardando {espera}s...")
            time.sleep(espera)
    return None

def coletar_prosas():
    coletados = {}
    estado = {
        "auth": None,
        "url_endpoint": None,
        "primeira_resposta": None,
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        context = browser.new_context(
            locale="pt-BR",
            timezone_id="America/Sao_Paulo",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1366, "height": 900},
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        page = context.new_page()

        def on_request(request):
            if "oportunidades/inscricoes_abertas" in request.url:
                if not estado["url_endpoint"]:
                    estado["url_endpoint"] = request.url
                auth = request.headers.get("authorization")
                if auth:
                    estado["auth"] = auth

        def on_response(response):
            try:
                if "/auth/oauth2/token" in response.url and response.status == 200:
                    data_tok = response.json()
                    tok = data_tok.get("access_token")
                    if tok and not estado["auth"]:
                        estado["auth"] = f"Bearer {tok}"

                if "oportunidades/inscricoes_abertas" in response.url and response.status == 200:
                    if not estado["url_endpoint"]:
                        estado["url_endpoint"] = response.url
                    if estado["primeira_resposta"] is None:
                        estado["primeira_resposta"] = response.json()
            except Exception:
                pass

        page.on("request", on_request)
        page.on("response", on_response)

        print(f"Acessando {URL_PROSAS} ...")
        resp = page.goto(URL_PROSAS, wait_until="domcontentloaded", timeout=60000)
        print(f"HTTP status: {resp.status if resp else 'N/A'} | Título: {page.title()}")

        # Aguarda o carregamento inicial dos editais na própria página pública
        for _ in range(20):
            if estado["primeira_resposta"] is not None:
                break
            page.wait_for_timeout(500)

        if estado["primeira_resposta"] is None:
            print("ERRO: A página abriu, mas o carregamento inicial de editais não chegou em 10s.")
            browser.close()
            return []

        novos_p1 = processar_payload_prosas(estado["primeira_resposta"], coletados, log_schema=True)
        meta = estado["primeira_resposta"].get("meta") if isinstance(estado["primeira_resposta"], dict) else {}
        print(f"Página 1: +{novos_p1} editais (total: {len(coletados)}) | meta={meta}")

        url_base = estado["url_endpoint"] or (
            "https://prosas.com.br/selecao/api/v2/third_party/oportunidades/inscricoes_abertas"
            "?include=area_interesses%2Cincentivador&page%5Bpage%5D=1&page%5Bsize%5D=20&sort="
        )

        # Avança as páginas dentro da própria sessão do navegador (100% gratuito)
        for pagina in range(2, MAX_PAGINAS + 1):
            if len(coletados) >= MAX_EDITAIS:
                print(f"Limite configurado de {MAX_EDITAIS} editais atingido.")
                break

            url_pag = montar_url_pagina(url_base, pagina)
            resultado = page.evaluate(
                """async ({ url, auth }) => {
                    const headers = { 'Accept': 'application/json' };
                    if (auth) headers['Authorization'] = auth;
                    const r = await fetch(url, { headers, credentials: 'include' });
                    let body = null;
                    try { body = await r.json(); } catch (e) {}
                    return { ok: r.ok, status: r.status, body };
                }""",
                {"url": url_pag, "auth": estado["auth"]},
            )

            if not resultado or not resultado.get("ok") or not resultado.get("body"):
                print(f"Página {pagina} encerrada (status={resultado.get('status') if resultado else 'erro'}).")
                break

            qtd_na_pagina = len(resultado["body"].get("data") or [])
            if qtd_na_pagina == 0:
                print(f"Página {pagina} vazia — fim da lista de editais abertos.")
                break

            novos = processar_payload_prosas(resultado["body"], coletados)
            print(f"Página {pagina}: +{novos} novos (total: {len(coletados)})")

            if novos == 0:
                break

            page.wait_for_timeout(400)

        browser.close()

    return list(coletados.values())[:MAX_EDITAIS]

if not editais:
    print("[ERRO] Coleta retornou 0 editais. Mantendo editais_prosas.json anterior.")
    raise SystemExit(1)

def main():
    editais = coletar_prosas()
    print(f"Total coletado nesta execução: {len(editais)}")

    if len(editais) < 10 and os.path.exists(ARQUIVO_SAIDA):
        try:
            with open(ARQUIVO_SAIDA, "r", encoding="utf-8") as f:
                antigo = json.load(f)
            qtd_antiga = len(antigo.get("editais", [])) if isinstance(antigo, dict) else len(antigo)
            if qtd_antiga > len(editais):
                print(f"AVISO: Coleta retornou {len(editais)} itens (base anterior tinha {qtd_antiga}). Mantendo base anterior.")
                sys.exit(1)
        except Exception:
            pass

    if len(editais) == 0:
        print("ERRO: Nenhum edital foi coletado da PROSAS.")
        sys.exit(1)

    tz_br = timezone(timedelta(hours=-3))
    saida = {
        "fonte": URL_PROSAS,
        "atualizado_em": datetime.now(tz_br).isoformat(),
        "total": len(editais),
        "total_editais": len(editais),
        "editais": editais,
    }

    with open(ARQUIVO_SAIDA, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, indent=2)

    print(f"Sucesso! {len(editais)} editais salvos em {ARQUIVO_SAIDA}.")


if __name__ == "__main__":
    main()
