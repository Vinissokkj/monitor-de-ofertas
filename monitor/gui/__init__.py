"""Interface gráfica (desktop) do Monitor de Ofertas.

Módulos:
  app_window   -> janela principal (cabeçalho de status, abas, log)
  search_tab   -> aba Buscar (cartões, gráfico, tabela)
  alerts_tab   -> aba Alertas
  settings_tab -> aba Configurações
  chart        -> gráfico de preços (matplotlib)
  login_bridge -> ponte thread do serviço <-> thread do Tk para os pedidos de login
  dispatcher   -> fila para executar código na thread do Tk
  dialogs      -> diálogos modais (login)
  helpers      -> funções puras (formatação, dados do gráfico) — testáveis sem Tk
  theme        -> cores, fontes, resource_path
  backend      -> adaptador para os módulos do núcleo (config, db, history, alerts, service)
"""
