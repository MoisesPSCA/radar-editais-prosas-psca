import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode, urlparse, parse_qs, urlunparse
from playwright.sync_api import sync_playwright

URL_PROSAS = "https://prosas.com.br/editais"
ARQUIVO_SAIDA = "editais_prosas.json"
MAX_EDITAIS = 600
MAX_PAGINAS = 30  # 30 páginas x 20 editais = 600 editais
RESUMO_PADRAO = "Consulte o regulamento completo na Central de Editais da PROSAS."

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
        return m_iso.group(1) if int(m_iso.group(1)[:4]) < 2090 else ""
    m_br = re.search(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m_br:
        return f"{m_br.group(3)}-{m_br.group(2)}-{m_br.group(1)}" if int(m_br.group(3)) < 2090 else ""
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


def extrair_valor_monetario_texto(texto_valor: str) -> float:
    if not texto_valor:
        return 0.0
    t = str(texto_valor).strip().lower()
    m = re.search(r"([\d\.,]+)\s*(bilh[õo]es|bilh[ãa]o|milh[õo]es|milh[ãa]o|mil)?", t)
    if not m:
        return 0.0
    num = limpar_numero(m.group(1))
    if num <= 0:
        return 0.0
    sufixo = m.group(2) or ""
    if sufixo.startswith("bilh"):
        num *= 1e9
    elif sufixo.startswith("milh"):
        num *= 1e6
    elif sufixo == "mil":
        num *= 1e3
    return float(num)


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

    # 3. Análise textual abrangente sobre texto_geral (enriquece com todos os perfis encontrados)
    tl = (texto_geral or "").lower()
    if tl.strip():
        padroes_perfis = [
            (
                "OSC / ONG",
                r"\boscs?\b|\bongs?\b|\boscips?\b|organizaç(?:ão|ões)\s+da\s+sociedade\s+civil|sem\s+fins\s+lucrativos|sem\s+fins\s+econômicos|terceiro\s+setor|\bmrosc\b|termo\s+de\s+colaboração|termo\s+de\s+fomento|associaç(?:ão|ões)|fundaç(?:ão|ões)\s+privad|instituto(?:s)?\s+(?:sem\s+fins|cultura|socia)|entidades?\s+(?:culturais|sociais|beneficentes|filantrópicas|sem\s+fins|de\s+assistência)|escolas?\s+de\s+samba|pontos?\s+de\s+cultura",
            ),
            (
                "MEI",
                r"\bmeis?\b|microempreendedor(?:es)?\s+individua(?:l|is)",
            ),
            (
                "Pessoa Física",
                r"pessoas?\s+físicas?|pessoas?\s+naturais?|\bpf\b|\bcpf\b|artistas?|agentes?\s+culturais?|produtores?\s+culturais?|mestres?\s+da\s+cultura|pesquisadores?|pesquisadoras?|bolsistas?|jornalistas?|escritores?|autores?|cineastas?|músicos?|atletas?|criadores?|profissionais?\s+autônomos?|inscrição\s+individual",
            ),
            (
                "Empresa",
                r"empresas?|com\s+fins\s+lucrativos|startups?|microempresas?|pequenas?\s+empresas?|médias?\s+empresas?|negócios?\s+de\s+impacto|produtoras?\s+(?:culturais?|audiovisuais?)|editoras?|cooperativas?|pessoas?\s+jurídicas?(?!\s+(?:de\s+direito\s+privado\s+)?sem\s+fins)|\bpjs?\b",
            ),
            (
                "Coletivos",
                r"coletivos?|grupos?\s+(?:culturais|artísticos|informais|comunitários|musicais|teatrais|de\s+dança|populares)|sem\s+constituição\s+jurídica|sem\s+cnpj|comunidades?\s+(?:tradicionais|quilombolas|indígenas)|companhias?\s+(?:de\s+reis|de\s+teatro|de\s+dança|artísticas?)|bandas?\s+(?:musicais|independentes)",
            ),
            (
                "Órgão Público",
                r"órgãos?\s+públicos?|órgãos?/entidades?\s+da\s+administração\s+pública|entidades?\s+públicas?|instituições?\s+públicas?|entes?\s+públicos?|entes?\s+federados?|consórcios?\s+públicos?|prefeituras?|governos?\s+(?:municipais?|estaduais?)|secretarias?\s+(?:municipais?|estaduais?)|escolas?\s+públicas?",
            ),
            (
                "Instituição de Ensino / Pesquisa",
                r"universidades?|instituições?\s+de\s+ensino|instituições?\s+científicas?|\bicts?\b|centros?\s+de\s+pesquisa|faculdades?|hubs?\s+de\s+inovação",
            ),
        ]
        for perfil, padrao in padroes_perfis:
            if re.search(padrao, tl):
                adicionar(perfil)
        tl_sem_mei = re.sub(r"microempreendedor(?:es)?\s+individua(?:l|is)", "", tl)
        if re.search(r"empreendedores?", tl_sem_mei):
            adicionar("Empresa")

    perfis_reais = [p for p in perfis if p and p != "Consultar Edital"]
    return perfis_reais or ["Consultar Edital"]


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

def detectar_internacional(attrs: dict, texto_geral: str, financiadora: str = "") -> bool:
    moeda = str(attrs.get("tipo_moeda") or "").strip().upper()
    if moeda and moeda not in ("BRL", "R$", "REAL", "REAIS"):
      return True
    texto_busca = f"{financiadora} {texto_geral}"
    if re.search(r"US\$|\bUSD\b|\bEUR\b|€|£|\bdólares\b|\bdolares\b|\beuros\b|\blibras esterlinas\b", texto_busca, re.IGNORECASE):
      return True
    padroes_internacionais = [
      r"\bonu\b", r"\bunesco\b", r"\bunicef\b", r"\bpnud\b", r"\bundp\b", r"\bunfpa\b", r"\bacnur\b", r"\bunhcr\b", r"\bfao\b", r"\boms\b", r"\boit\b", r"banco mundial", r"world bank", r"\bbid\b", r"\bidb\b", r"banco interamericano", r"inter-american", r"união europeia", r"uniao europeia", r"european union", r"comissão europeia", r"european commission", r"\boea\b", r"\boei\b",
        r"iberescena", r"ibermúsicas", r"ibermusicas", r"ibermedia", r"ibercultura", r"ibermuseus", r"iberarquivos", r"iberorquestras", r"embaixada", r"consulado", r"usaid", r"\bgiz\b", r"\bkfw\b", r"jica", r"aecid", r"british council", r"goethe", r"institut français", r"institut francais", r"instituto cervantes", r"instituto camões", r"instituto camoes", r"aliança francesa", r"alianca francesa", r"fulbright", r"daad", r"chevening", r"erasmus", r"horizon europe", r"ukaid", r"norad", r"cosude",
        r"rainforest trust", r"ford foundation", r"fundação ford", r"fundacao ford", r"open society", r"rockefeller", r"gates foundation", r"bill & melinda", r"bloomberg", r"national geographic", r"mozilla", r"google\.org", r"ashoka", r"skoll", r"wellcome trust", r"macarthur", r"hewlett", r"packard", r"moore foundation", r"oak foundation", r"laudes foundation", r"climateworks", r"conservation international", r"fundo global", r"global fund", r"green climate fund", r"fundo verde do clima", r"\bgef\b",
        r"prince claus", r"príncipe claus", r"principe claus", r"tinker foundation", r"rotary foundation", r"kellogg foundation", r"pulitzer center", r"luminate", r"freedom house", r"national endowment", r"governo do japão", r"governo do japao", r"governo da alemanha", r"governo do reino unido", r"governo dos estados unidos", r"governo da frança", r"governo da franca", r"governo da noruega", r"cooperação internacional", r"cooperacao internacional", r"fundo internacional", r"financiamento internacional", r"recursos internacionais", r"recurso internacional", r"instituição estrangeira", r"instituicao estrangeira", r"edital internacional", r"chamada internacional",
    ]
    return any(re.search(p, texto_busca, re.IGNORECASE) for p in padroes_internacionais)
    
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
            for k_fin in ("nome_incentivador", "nome_empresa", "incentivador", "patrocinador", "financiadora", "financiador", "instituicao"):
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
        )[:8000]
        if not resumo:
            resumo = RESUMO_PADRAO

        data_inicio = normalizar_data(
            attrs.get("inicio_inscricoes")
            or attrs.get("data_inicio_inscricao")
            or attrs.get("data_inicio")
            or attrs.get("inscricao_inicio")
            or attrs.get("dataInicio")
        )
        data_fim = normalizar_data(
            attrs.get("encerramento_das_inscricoes")
            or attrs.get("data_limite_inscricao_sem_rascunho")
            or attrs.get("prazo")
            or attrs.get("fim_inscricoes")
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
            or "sempre" in str(attrs.get("prazo") or "").lower()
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
            "internacional": detectar_internacional(attrs, texto_geral, financiadora),
            "moeda": str(attrs.get("tipo_moeda") or "BRL").strip() or "BRL",
            "link": link,
        }

    return novos


def enriquecer_editais(editais: list, auth: str | None) -> None:
    if not editais:
        return

    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    headers_api = {
        "Accept": "application/json",
        "User-Agent": ua,
        "Origin": "https://prosas.com.br",
        "Referer": "https://prosas.com.br/editais",
    }
    if auth:
        headers_api["Authorization"] = auth

    headers_html = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "User-Agent": ua,
        "Referer": "https://prosas.com.br/editais",
    }

    re_total = re.compile(
        r"(?:montante(?:\s+total)?|or[çc]amento(?:\s+total)?|recursos?\s+dispon[íi]ve(?:l|is)|valor\s+total|investimento\s+total|fundo\s+total)[^R$]{0,50}R\$\s*([\d\.,]+(?:\s*(?:bilh[õo]es|bilh[ãa]o|milh[õo]es|milh[ãa]o|mil))?)",
        re.IGNORECASE,
    )
    re_projeto = re.compile(
        r"(?:valor\s+m[áa]ximo(?:\s+por\s+projeto)?|por\s+projeto|apoio\s+de\s+at[ée]|at[ée]\s+R\$\s*(?=[\d\.,])|teto\s+(?:de|por\s+projeto))[^R$]{0,40}R\$\s*([\d\.,]+(?:\s*(?:bilh[õo]es|bilh[ãa]o|milh[õo]es|milh[ãa]o|mil))?)",
        re.IGNORECASE,
    )
    re_meta_desc = re.compile(
        r'<meta\s+name=["\']description["\']\s+content=["\']([^"\']+)["\']',
        re.IGNORECASE,
    )

    def processar_um(idx: int, edital: dict):
        eid = edital.get("id")
        if not eid:
            return

        # 1. Tenta API de detalhes do edital
        url_api = f"https://prosas.com.br/selecao/api/v2/third_party/oportunidades/{eid}"
        try:
            req = urllib.request.Request(url_api, headers=headers_api, method="GET")
            with urllib.request.urlopen(req, timeout=12) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                    data = payload.get("data") if isinstance(payload, dict) else None
                    attrs = data.get("attributes") if isinstance(data, dict) else None
                    if isinstance(attrs, dict):
                        if idx == 0:
                            print("Campos detalhe 1º edital:", list(attrs.keys()))
                            rels = data.get("relationships") if isinstance(data, dict) else None
                            if isinstance(rels, dict) and rels:
                                print("Relacionamentos detalhe 1º edital:", list(rels.keys()))

                        if edital.get("valorTotal", 0) == 0:
                            vt = limpar_numero(
                                attrs.get("valor_total_disponivel") or attrs.get("valor_total")
                                or attrs.get("valorTotal")
                                or attrs.get("valor_disponivel")
                                or attrs.get("orcamento")
                                or attrs.get("valor")
                            )
                            if vt > 0:
                                edital["valorTotal"] = vt

                        if edital.get("valorProjeto", 0) == 0:
                            vp = limpar_numero(
                                attrs.get("valor_limite") or attrs.get("valor_maximo_por_projeto")
                                or attrs.get("valor_por_projeto")
                                or attrs.get("valorProjeto")
                                or attrs.get("valor_maximo")
                                or attrs.get("valor_maximo_projeto")
                                or attrs.get("valor_minimo")
                                or attrs.get("valor_teto")
                                or attrs.get("teto_projeto")
                            )
                            if vp > 0:
                                edital["valorProjeto"] = vp

                        if not edital.get("resumo") or edital.get("resumo") == RESUMO_PADRAO:
                            res = limpar_html(
                                attrs.get("descricao")
                                or attrs.get("resumo")
                                or attrs.get("objetivo")
                                or attrs.get("sobre")
                                or attrs.get("apresentacao")
                                or ""
                            )[:8000]
                            if res:
                                edital["resumo"] = res

                        if not edital.get("dataFim"):
                            df = normalizar_data(
                                attrs.get("data_final_inscricoes") or attrs.get("encerramento_das_inscricoes")
                                or attrs.get("data_limite_inscricao_sem_rascunho")
                                or attrs.get("prazo")
                                or attrs.get("fim_inscricoes")
                                or attrs.get("data_fim_inscricao")
                                or attrs.get("data_fim")
                                or attrs.get("data_termino")
                                or attrs.get("termino_inscricoes")
                                or attrs.get("data_encerramento")
                                or attrs.get("dataFim")
                            )
                            if df:
                                edital["dataFim"] = df
                                edital["sempreAberto"] = False

                        areas_txt = " ".join(edital.get("areas") or [])
                        texto_geral = f"{edital.get('nome', '')} {edital.get('resumo', '')} {areas_txt}"
                        edital["internacional"] = bool(edital.get("internacional") or detectar_internacional(attrs, texto_geral, edital.get("financiadora", "")))
                        if not edital.get("abrangencia") or edital.get("abrangencia") == "Nacional":
                            nova_abr = normalizar_abrangencia(attrs, texto_geral)
                            if nova_abr:
                                edital["abrangencia"] = nova_abr

                        moeda_api = str(attrs.get("tipo_moeda") or "").strip()
                        if moeda_api:
                            edital["moeda"] = moeda_api
                            
                        perfis_atuais = [p for p in (edital.get("quemPode") or []) if p and p != "Consultar Edital"]
                        novos_perfis = [p for p in normalizar_perfis(attrs, texto_geral) if p and p != "Consultar Edital"]
                        for np in novos_perfis:
                            if np not in perfis_atuais:
                                perfis_atuais.append(np)
                        edital["quemPode"] = perfis_atuais or ["Consultar Edital"]

                        if edital.get("valorTotal", 0) == 0 or edital.get("valorProjeto", 0) == 0:
                            desc_api = limpar_html(attrs.get("descricao") or attrs.get("resumo") or "")
                            if desc_api:
                                if edital.get("valorTotal", 0) == 0:
                                    m_tot_api = re_total.search(desc_api)
                                    if m_tot_api:
                                        vt_api = extrair_valor_monetario_texto(m_tot_api.group(1))
                                        if vt_api > 0:
                                            edital["valorTotal"] = vt_api
                                if edital.get("valorProjeto", 0) == 0:
                                    m_proj_api = re_projeto.search(desc_api)
                                    if m_proj_api:
                                        vp_api = extrair_valor_monetario_texto(m_proj_api.group(1))
                                        if vp_api > 0:
                                            edital["valorProjeto"] = vp_api
                        return
        except Exception:
            pass

        # 2. Fallback via HTML público caso ainda não tenha valores financeiros
        if edital.get("valorTotal", 0) == 0 and edital.get("valorProjeto", 0) == 0:
            link = edital.get("link") or f"https://prosas.com.br/editais/{eid}"
            try:
                req_html = urllib.request.Request(link, headers=headers_html, method="GET")
                with urllib.request.urlopen(req_html, timeout=12) as resp_html:
                    if resp_html.status == 200:
                        html = resp_html.read().decode("utf-8", errors="replace")
                        if not edital.get("resumo") or edital.get("resumo") == RESUMO_PADRAO:
                            m_desc = re_meta_desc.search(html)
                            if m_desc:
                                desc_limpa = limpar_html(m_desc.group(1))[:8000]
                                if desc_limpa:
                                    edital["resumo"] = desc_limpa

                        texto_plano = limpar_html(html)
                        m_tot = re_total.search(texto_plano)
                        if m_tot:
                            vt = extrair_valor_monetario_texto(m_tot.group(1))
                            if vt > 0:
                                edital["valorTotal"] = vt

                        m_proj = re_projeto.search(texto_plano)
                        if m_proj:
                            vp = extrair_valor_monetario_texto(m_proj.group(1))
                            if vp > 0:
                                edital["valorProjeto"] = vp
            except Exception:
                pass

    print(f"Enriquecendo {len(editais)} editais (API de detalhe + fallback HTML)...")
    with ThreadPoolExecutor(max_workers=12) as executor:
        futures = [executor.submit(processar_um, idx, ed) for idx, ed in enumerate(editais)]
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception:
                pass

    com_prazo = sum(1 for e in editais if e.get("dataFim"))
    com_total = sum(1 for e in editais if (e.get("valorTotal") or 0) > 0)
    com_proj = sum(1 for e in editais if (e.get("valorProjeto") or 0) > 0)
    com_perfil = sum(1 for e in editais if e.get("quemPode") and e.get("quemPode") != ["Consultar Edital"])
    sem_perfil = len(editais) - com_perfil
    internacionais = sum(1 for e in editais if e.get("internacional"))
    print(
        f"Resumo enriquecimento: {com_prazo}/{len(editais)} com dataFim | "
        f"{com_total}/{len(editais)} com valorTotal > 0 | "
        f"{com_proj}/{len(editais)} com valorProjeto > 0 | "
        f"{com_perfil}/{len(editais)} com perfil identificado | "
        f"{sem_perfil}/{len(editais)} em Consultar Edital"
                f" | {internacionais}/{len(editais)} internacionais"
    )


def montar_url_pagina(url_base: str, numero_pagina: int) -> str:
    parsed = urlparse(url_base)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    qs["page[page]"] = [str(numero_pagina)]
    if "page[size]" not in qs:
        qs["page[size]"] = ["20"]
    nova_query = urlencode(qs, doseq=True)
    return urlunparse(parsed._replace(query=nova_query))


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
        page.route("**/*.{png,jpg,jpeg,gif,webp,svg,woff,woff2,ttf}", lambda route: route.abort())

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
            headers_req = {"Accept": "application/json", "Origin": "https://prosas.com.br", "Referer": "https://prosas.com.br/editais"}
            if estado["auth"]:
                headers_req["Authorization"] = estado["auth"]
            body = None
            ultimo_status = "erro"
            for tentativa in range(2):
                try:
                    resp_api = context.request.get(url_pag, headers=headers_req, timeout=30000)
                    ultimo_status = resp_api.status
                    if resp_api.ok:
                        body = resp_api.json()
                        break
                except Exception as exc:
                    ultimo_status = f"erro: {exc}"
                page.wait_for_timeout(800)
            if not body:
                print(f"Página {pagina} encerrada (status={ultimo_status}).")
                break
            qtd_na_pagina = len(body.get("data") or [])
            if qtd_na_pagina == 0:
                print(f"Página {pagina} vazia — fim da lista de editais abertos.")
                break
            novos = processar_payload_prosas(body, coletados)
            print(f"Página {pagina}: +{novos} novos (total: {len(coletados)})")

            if novos == 0:
                break

            page.wait_for_timeout(400)

        browser.close()

    lista = list(coletados.values())[:MAX_EDITAIS]
    enriquecer_editais(lista, estado["auth"])
    return lista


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
        json.dump(saida, f, ensure_ascii=False, separators=(",", ":"))

    print(f"Sucesso! {len(editais)} editais salvos em {ARQUIVO_SAIDA}.")


if __name__ == "__main__":
    main()
