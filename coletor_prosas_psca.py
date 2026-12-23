import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

URL_PROSAS = "https://prosas.com.br/editais"
ARQUIVO_SAIDA = "editais_prosas.json"
MAX_EDITAIS = 600

MAPA_AREAS = {
    "cultura": "Cultura e Artes",
    "arte": "Cultura e Artes",
    "música": "Cultura e Artes",
    "musica": "Cultura e Artes",
    "audiovisual": "Cultura e Artes",
    "patrimônio": "Cultura e Artes",
    "patrimonio": "Cultura e Artes",
    "educa": "Educação",
    "ensino": "Educação",
    "ambiente": "Meio Ambiente",
    "sustentab": "Meio Ambiente",
    "clima": "Meio Ambiente",
    "esporte": "Esporte",
    "inova": "Inovação e Tecnologia",
    "tecnolog": "Inovação e Tecnologia",
    "saúde": "Saúde",
    "saude": "Saúde",
}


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


def extrair_de_json_api(payload, coletados: dict):
    """Percorre qualquer JSON interceptado da PROSAS e extrai editais."""
    if isinstance(payload, list):
        for item in payload:
            extrair_de_json_api(item, coletados)
    elif isinstance(payload, dict):
        nome = (
            payload.get("nome")
            or payload.get("titulo")
            or payload.get("name")
            or payload.get("title")
        )
        tem_sinal_edital = any(
            k in payload
            for k in (
                "data_fim", "dataFim", "data_termino", "encerramento", "inscricao_fim",
                "patrocinador", "financiador", "valor_total", "sempre_aberto", "fluxo_continuo",
                "areas_interesse", "publico_alvo", "slug", "url", "data_inicio", "inscricoes"
            )
        )
        if nome and isinstance(nome, str) and len(nome.strip()) > 4 and tem_sinal_edital:
            eid = str(payload.get("id") or payload.get("slug") or nome.strip()[:60])
            data_fim = normalizar_data(
                payload.get("data_fim")
                or payload.get("dataFim")
                or payload.get("data_termino")
                or payload.get("inscricao_fim")
                or payload.get("data_encerramento")
            )
            data_inicio = normalizar_data(
                payload.get("data_inicio")
                or payload.get("dataInicio")
                or payload.get("inscricao_inicio")
            )
            sempre = bool(
                payload.get("sempre_aberto")
                or payload.get("sempreAberto")
                or payload.get("fluxo_continuo")
                or (not data_fim)
            )
            resumo = (
                payload.get("resumo")
                or payload.get("descricao")
                or payload.get("objetivo")
                or "Consulte o regulamento completo na plataforma PROSAS."
            )
            resumo = re.sub(r"<[^>]+>", " ", str(resumo))
            resumo = re.sub(r"\s+", " ", resumo).strip()[:420]

            financiadora = (
                payload.get("financiadora")
                or payload.get("financiador")
                or payload.get("patrocinador")
                or payload.get("instituicao")
                or "PROSAS / Parceiro"
            )
            if isinstance(financiadora, dict):
                financiadora = financiadora.get("nome") or financiadora.get("name") or "PROSAS / Parceiro"

            areas_raw = payload.get("area") or payload.get("areas_interesse") or payload.get("areas") or ""
            if isinstance(areas_raw, list):
                areas_txt = " ".join(str(a.get("nome", a) if isinstance(a, dict) else a) for a in areas_raw)
            else:
                areas_txt = str(areas_raw)

            quem_raw = payload.get("quem_pode") or payload.get("quemPode") or payload.get("proponentes") or ["Consultar Edital"]
            if isinstance(quem_raw, list):
                quem_pode = [str(q.get("nome", q) if isinstance(q, dict) else q).strip() for q in quem_raw if q]
            else:
                quem_pode = [p.strip() for p in re.split(r"[;|,]", str(quem_raw)) if p.strip()]
            if not quem_pode:
                quem_pode = ["Consultar Edital"]

            slug = payload.get("slug") or payload.get("id")
            link = payload.get("link") or payload.get("url")
            if not link:
                link = f"https://prosas.com.br/editais/{slug}" if slug else URL_PROSAS
            elif isinstance(link, str) and link.startswith("/"):
                link = f"https://prosas.com.br{link}"

            abrangencia = payload.get("abrangencia") or payload.get("estado") or payload.get("uf") or "Nacional"
            if isinstance(abrangencia, list):
                abrangencia = ", ".join(str(x) for x in abrangencia[:3]) or "Nacional"

            coletados[eid] = {
                "id": eid,
                "nome": nome.strip(),
                "area": classificar_area(f"{areas_txt} {nome} {resumo}"),
                "resumo": resumo,
                "quemPode": quem_pode,
                "financiadora": str(financiadora).strip(),
                "dataInicio": data_inicio,
                "dataFim": data_fim,
                "sempreAberto": sempre,
                "valorTotal": limpar_numero(payload.get("valor_total") or payload.get("valorTotal") or payload.get("valor")),
                "valorProjeto": limpar_numero(payload.get("valor_por_projeto") or payload.get("valorProjeto") or payload.get("valor_maximo")),
                "abrangencia": str(abrangencia).strip() or "Nacional",
                "link": link,
            }

        for v in payload.values():
            if isinstance(v, (dict, list)):
                extrair_de_json_api(v, coletados)


def coletar_prosas():
    coletados_api = {}
    coletados_dom = {}
    urls_json_vistas = []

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

        def on_response(response):
            try:
                ct = response.headers.get("content-type", "")
                if "json" in ct.lower() and "prosas" in response.url.lower():
                    if len(urls_json_vistas) < 15:
                        urls_json_vistas.append(f"{response.status} {response.url}")
                    if response.status == 200:
                        data = response.json()
                        extrair_de_json_api(data, coletados_api)
            except Exception:
                pass

        page.on("response", on_response)

        print(f"Acessando {URL_PROSAS} ...")
        resp = page.goto(URL_PROSAS, wait_until="domcontentloaded", timeout=60000)
        status_http = resp.status if resp else "sem resposta"
        page.wait_for_timeout(6000)

        titulo_pagina = page.title()
        print(f"HTTP status: {status_http} | Título da página: {titulo_pagina}")

        # Tenta fechar banner de cookies caso cubra botões
        for sel_cookie in ["button:has-text('Aceitar')", "button:has-text('Entendi')", "button:has-text('Continuar')"]:
            try:
                btn_c = page.locator(sel_cookie).first
                if btn_c.is_visible(timeout=500):
                    btn_c.click()
                    page.wait_for_timeout(500)
            except Exception:
                pass

        sem_novos = 0
        for passo in range(1, 55):
            total_atual = max(len(coletados_api), len(coletados_dom))
            if total_atual >= MAX_EDITAIS:
                print(f"Limite de {MAX_EDITAIS} editais atingido.")
                break

            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(2000)

            clicou = False
            for seletor in [
                "button:has-text('Carregar mais')",
                "a:has-text('Carregar mais')",
                "button:has-text('Ver mais')",
                "a:has-text('Próxima')",
                "button:has-text('Próxima')",
                "[aria-label='Next']",
                ".pagination .next a",
            ]:
                try:
                    btn = page.locator(seletor).first
                    if btn.is_visible(timeout=800):
                        btn.click()
                        page.wait_for_timeout(2500)
                        clicou = True
                        break
                except Exception:
                    continue

            links_cards = page.evaluate("""() => {
                const cards = [];
                document.querySelectorAll("a[href*='/editais/']").forEach(a => {
                    const href = a.getAttribute('href') || '';
                    if (!/\\/editais\\/\\d+/.test(href) && !/\\/editais\\/[a-z0-9-]{4,}/i.test(href)) return;
                    const box = a.closest('article, .card, .edital, li, div') || a;
                    const texto = (box.innerText || a.innerText || '').trim();
                    const tituloEl = box.querySelector('h1,h2,h3,h4,strong') || a;
                    const nome = (tituloEl.innerText || '').trim();
                    if (nome.length > 5) {
                        cards.push({ nome, href, texto: texto.slice(0, 500) });
                    }
                });
                return cards;
            }""")

            for c in links_cards:
                href = c["href"]
                full_link = href if href.startswith("http") else f"https://prosas.com.br{href}"
                cid = re.sub(r"[^a-z0-9]", "", href.lower())[-24:] or c["nome"][:40]
                if cid not in coletados_dom:
                    txt = c["texto"]
                    data_fim = normalizar_data(txt)
                    sempre = ("sempre aberto" in txt.lower()) or ("fluxo contínuo" in txt.lower()) or (not data_fim)
                    coletados_dom[cid] = {
                        "id": cid,
                        "nome": c["nome"],
                        "area": classificar_area(f"{c['nome']} {txt}"),
                        "resumo": re.sub(r"\s+", " ", txt)[:360],
                        "quemPode": ["Consultar Edital"],
                        "financiadora": "PROSAS / Parceiro",
                        "dataInicio": "",
                        "dataFim": data_fim,
                        "sempreAberto": sempre,
                        "valorTotal": 0,
                        "valorProjeto": 0,
                        "abrangencia": "Nacional",
                        "link": full_link,
                    }

            novo_total = max(len(coletados_api), len(coletados_dom))
            print(f"Passo {passo}: API={len(coletados_api)} | DOM={len(coletados_dom)} | clicou={clicou}")
            if novo_total == total_atual:
                sem_novos += 1
                if sem_novos >= 3:
                    break
            else:
                sem_novos = 0

        if len(coletados_api) == 0 and len(coletados_dom) == 0:
            print("=== DIAGNÓSTICO DE FALHA ===")
            print("URLs JSON interceptadas:", urls_json_vistas)
            print("Trecho visível da página:", page.inner_text("body")[:600].replace("\n", " "))

        browser.close()

    lista_final = (
        list(coletados_api.values())
        if len(coletados_api) >= len(coletados_dom)
        else list(coletados_dom.values())
    )
    return lista_final[:MAX_EDITAIS]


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
        print("ERRO: Nenhum edital foi coletado da PROSAS. Veja o bloco DIAGNOSTICO DE FALHA acima.")
        sys.exit(1)

    tz_br = timezone(timedelta(hours=-3))
    saida = {
        "atualizado_em": datetime.now(tz_br).isoformat(),
        "fonte": URL_PROSAS,
        "total": len(editais),
        "editais": editais,
    }

    with open(ARQUIVO_SAIDA, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, indent=2)

    print(f"Sucesso! {len(editais)} editais salvos em {ARQUIVO_SAIDA}.")


if __name__ == "__main__":
    main()
