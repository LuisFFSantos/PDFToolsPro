"""Tela 'Montar documento': engine PDF puro, autenticação Microsoft e cliente Graph.

Módulos:
- engine: manipulação de PDFs (pypdf/PyMuPDF), sem Streamlit e sem rede.
- auth:   device code flow (Microsoft identity platform), sem Streamlit.
- graph:  cliente Microsoft Graph mínimo (links SharePoint/OneDrive, conversão Word).
- ui:     tela Streamlit; único módulo que conhece st.session_state.
"""
