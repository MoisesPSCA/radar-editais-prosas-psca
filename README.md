# 🎯 P$C&A — Radar de Editais PROSAS

Painel executivo interativo para acompanhamento, filtragem e análise de oportunidades de fomento coletadas automaticamente da plataforma **PROSAS** (`prosas.com.br/editais`), desenvolvido sob a metodologia de **Gestão Cultural Baseada em Evidências** da **P$C&A — Pescador Cultura & Arte**.

---

## ✨ Principais Funcionalidades

- **KPIs Dinâmicos:** Cálculo em tempo real de editais ativos, montante total disponível (R$), ticket médio por projeto e alertas de prazos críticos ($\le 15$ dias).
- **Separação por Áreas:** Abas dedicadas para *Cultura e Artes, Educação, Meio Ambiente, Esporte, Assistência Social e Direitos Humanos, Inovação e Tecnologia e Saúde*.
- **Visualizações Analíticas (Chart.js):** Gráfico de recursos disponíveis por área e distribuição por perfil elegível (PF, MEI, OSC/ONG, Empresas, Coletivos e Órgãos Públicos).
- **Visão em Cards e Tabela:** Alternância rápida entre cards detalhados e tabela analítica, com modal de checklist de elegibilidade e exportação em CSV.
- **Coleta 100% Automatizada:** Robô em Python + Playwright executado via GitHub Actions 3x ao dia (08h, 14h e 20h — horário de Brasília), publicando o JSON atualizado e o painel no GitHub Pages.

---

## 📁 Estrutura do Repositório

```text
.
├── .github/
│   └── workflows/
│       └── atualizar_prosas.yml   # Automação de coleta + deploy no GitHub Pages
├── coletor_prosas_psca.py         # Script Python (Playwright + BeautifulSoup)
├── dashboard_psca_prosas.html     # Dashboard executivo (Single-File HTML)
├── editais_prosas.json            # Base JSON gerada/atualizada automaticamente
└── README.md
```

---

## 🚀 Como Ativar no seu GitHub

### 1. Configurar Permissões do GitHub Actions
1. Acesse **Settings → Actions → General**.
2. Em **Workflow permissions**, selecione **Read and write permissions** e clique em **Save**.

### 2. Ativar o GitHub Pages
1. Acesse **Settings → Pages**.
2. Em **Build and deployment → Source**, selecione **GitHub Actions**.

### 3. Executar a Primeira Coleta e Publicação
1. Vá até a aba **Actions**.
2. Selecione o workflow **Atualizar Editais PROSAS & Publicar Dashboard - P$C&A**.
3. Clique em **Run workflow**.

Ao finalizar, seu painel estará publicado e acessível em:
`https://<seu-usuario>.github.io/<nome-do-repositorio>/`

E o feed JSON em tempo real estará disponível em:
`https://<seu-usuario>.github.io/<nome-do-repositorio>/editais_prosas.json`

---

## 💻 Execução Local (Opcional)

Caso queira rodar o coletor manualmente na sua máquina:

```bash
pip install playwright beautifulsoup4 requests
playwright install chromium
python coletor_prosas_psca.py
```

Depois, abra o arquivo `dashboard_psca_prosas.html` no navegador, clique em **Sincronizar / Importar Dados** e carregue o `editais_prosas.json` gerado.

---

## 📄 Licença e Créditos

Desenvolvido por **P$C&A — Pescador Cultura & Arte** (CNPJ: `34.399.332/0001-02`).  
Fonte primária de oportunidades: [Central de Editais PROSAS](https://prosas.com.br/editais).
