"""Script mínimo para AppTest da tela 'Montar documento' isolada."""
import streamlit as st

from montar_documento.ui import exibir_menu_montar_documento

exibir_menu_montar_documento(coluna=st.container())
