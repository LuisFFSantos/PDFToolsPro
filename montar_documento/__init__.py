"""Tela 'Montar documento': engine PDF puro, conversão Word local e UI.

Módulos:
- engine:    manipulação de PDFs (pypdf/PyMuPDF), sem Streamlit e sem rede.
- converter: Word → PDF com LibreOffice headless (local, sem rede, sem login).
- ui:        tela Streamlit; único módulo que conhece st.session_state.
"""
