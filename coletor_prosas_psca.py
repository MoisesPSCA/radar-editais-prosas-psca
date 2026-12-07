import json
import re
import time
from datetime import datetime
from typing import List, Dict, Optional
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

URL_PROSAS = "https://prosas.com.br/editais"
ARQUIVO_SAIDA = "editais_prosas.json"

# Mapeamento para as 7 áreas oficiais do Dashboard P$C&A
MAPA_AREAS = {
    "cultura": "Cultura e Artes",
    "arte": "Cultura e Artes",
    "música": "Cultura e Artes",
    "audiovisual": "Cultura e Artes",
    "patrimônio": "Cultura e Artes",
    "educação": "Educação",
    "ensino": "Educação",
    "meio ambiente": "Meio Ambiente",
    "sustentabilidade": "Meio Ambiente",
    "clima": "Meio Ambiente",
    "esporte": "Esporte",
    "assistência": "Assistência Social e Direitos Humanos",
    "direitos humanos": "Assistência Social e Direitos Humanos",
    "social": "Assistência Social e Direitos Humanos",
    "inovação": "Inovação e Tecnologia",
    "tecnologia": "Inovação e Tecnologia",
    "startup": "Inovação e Tecnologia",
    "saúde": "Saúde",
}


def classificar_area(texto: str) -> str:
    """Normaliza o texto bruto da PROSAS para uma das 7 áreas do painel."""
    texto_lower = texto.lower()
    for chave, area_padrao in MAPA_AREAS.items():
        if chave in texto_lower:
            return area_padrao
    return "Assistência Social e Direitos Humanos"


def extrair_valor_monetario(texto: str) -> float:
    """Converte strings como 'R$ 1.500.000,00' ou 'R$ 40 mil' em float."""
    if not texto:
        return 0.0
    texto_limpo = texto.lower().replace("\xa0", " ")

    # Padrão: R$ 40 mil / R$ 2 milhões
    match_extenso = re.search(r"r\$\s*([\d.,]+)\s*(mil|milh[õo]es|milh[ãa]o)", texto_limpo)
    if match_extenso:
        num = float(match_extenso.group(1).replace(".", "").replace(",", "."))
        fator = 1_000_000 if "milh" in match_extenso.group(2) else 1_000
        return round(num * fator, 2)

    # Padrão numérico: R$ 40.000,00
    match_num = re.search(r"r\$\s*([\d.]+,\d{2}|\d+(?:\.\d{3})+)", texto_limpo)
    if match_num:
        valor_str = match_num.group(1).replace(".", "").replace(",", ".")
        try:
            return float(valor_str)
        except ValueError:
            return 0.0
    return 0.0


def extrair_data_iso(texto: str) -> Optional[str]:
    """Converte datas no formato DD/MM/AAAA para YYYY-MM-DD."""
    if not texto:
        return None
    match = re.search(r"(\d{2})/(\d{2})/(\d{4})", texto)
    if match:
        dia, mes, ano = match.groups()
        return f"{ano}-{mes}-{dia}"
    return None


def extrair_quem_pode(texto: str) -> List[str]:
    """Identifica perfis elegíveis a partir do texto do edital."""
    texto_lower = texto.lower()
    perfis = []
    mapa_perfis = {
        "Pessoa Física": ["pessoa física", "pessoas físicas", "pf", "artista", "proponente individual"],
        "MEI": ["mei", "microempreendedor"],
        "OSC / ONG": ["osc", "ong", "sem fins lucrativos", "organização da sociedade civil", "associação", "instituto"],
        "Empresa": ["empresa", "pessoa jurídica", "pj", "com fins lucrativos", "startup"],
        "Órgão Público": ["prefeitura", "órgão público", "município", "secretaria"],
    }
    for perfil, termos in mapa_perfis.items():
        if any(t in texto_lower for t in termos):
            perfis.append(perfil)
    return perfis if perfis else ["Consultar Edital"]


def coletar_editais_prosas(max_paginas: int = 3) -> List[Dict]:
    """Raspa a listagem de editais abertos na PROSAS via Playwright."""
    editais_estruturados = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        print(f"Acessando {URL_PROSAS}...")
        page.goto(URL_PROSAS, wait_until="networkidle", timeout=60000)
        time.sleep(3)

        # Rola a página para carregar cards dinâmicos (lazy loading)
        for _ in range(max_paginas):
            page.mouse.wheel(0, 3000)
            time.sleep(2)

        html = page.content()
        browser.close()

    soup = BeautifulSoup(html, "html.parser")

    # Seletores resilientes para cards de editais na PROSAS
    cards = soup.select("a[href*='/editais/'], div.edital-card, article")
    links_vistos = set()

    for idx, card in enumerate(cards, start=1):
        href = card.get("href") or (card.find("a")["href"] if card.find("a") else "")
        if not href or "/editais/" not in href:
            continue

        link_completo = href if href.startswith("http") else f"https://prosas.com.br{href}"
        if link_completo in links_vistos:
            continue
        links_vistos.add(link_completo)

        texto_card = " ".join(card.get_text(separator=" ").split())
        if len(texto_card) < 25:
            continue

        titulo_el = card.find(["h2", "h3", "h4", "strong"])
        nome = titulo_el.get_text(strip=True) if titulo_el else texto_card[:90]

        datas_encontradas = re.findall(r"\d{2}/\d{2}/\d{4}", texto_card)
        data_inicio = extrair_data_iso(datas_encontradas[0]) if len(datas_encontradas) >= 2 else datetime.now().strftime("%Y-%m-%d")
        data_fim = extrair_data_iso(datas_encontradas[-1]) if datas_encontradas else ""

        valor_total = extrair_valor_monetario(texto_card)

        edital = {
            "id": f"prosas-{idx:03d}",
            "nome": nome,
            "area": classificar_area(texto_card),
            "resumo": texto_card[:280] + ("..." if len(texto_card) > 280 else ""),
            "quem_pode": extrair_quem_pode(texto_card),
            "financiador": "PROSAS / Instituição Parceira",
            "data_inicio": data_inicio,
            "data_fim": data_fim,
            "valor_total": valor_total,
            "valor_por_projeto": 0.0,
            "abrangencia": "Nacional",
            "link": link_completo,
            "status": "Aberto",
            "atualizado_em": datetime.now().isoformat(timespec="seconds"),
        }
        editais_estruturados.append(edital)

    return editais_estruturados


def salvar_json(dados: List[Dict], caminho: str = ARQUIVO_SAIDA) -> None:
    payload = {
        "fonte": "PROSAS",
        "atualizado_em": datetime.now().isoformat(timespec="seconds"),
        "total_editais": len(dados),
        "editais": dados,
    }
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Sucesso: {len(dados)} editais exportados para '{caminho}'.")


if __name__ == "__main__":
    resultado = coletar_editais_prosas(max_paginas=3)
    salvar_json(resultado)