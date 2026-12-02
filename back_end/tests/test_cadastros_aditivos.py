"""Catálogo e migração aditiva em bancos descartáveis, sem abrir dados reais."""
from sqlalchemy import create_engine, inspect, text

from models.banco import Base
from models.operacao import ArquivoCadastro, EventoCadastro
from test_api_operacao import operacao, headers, post, obter


def test_fruta_arquivo_preserva_lotes_e_nao_reativa_identidade(operacao, banco):
    fruta = post(operacao, 'frutas', {'nome': 'Fruta teste', 'temp_min_c': 1, 'temp_max_c': 3,
                  'umidade_min_pct': 80, 'umidade_max_pct': 90, 'fonte': 'teste'}, codigo=201)
    resposta = operacao.patch('frutas/' + fruta['id'], headers=headers(), json={
        'version': fruta['version'], 'reason': 'Correção da referência', 'nome': 'Fruta corrigida'})
    assert resposta.status_code == 200
    fruta = resposta.json()
    post(operacao, 'frutas/' + fruta['id'] + '/arquivar', {'version': fruta['version'], 'reason': 'Cadastro incorreto'}, chave='arquivo-fruta')
    assert fruta['id'] not in [f['id'] for f in obter(operacao, 'frutas')]
    historico = obter(operacao, 'cadastros/fruta/' + fruta['id'] + '/historico')
    assert [e['action'] for e in historico['items']] == ['arquivar', 'editar', 'criar']
    assert operacao.patch('frutas/' + fruta['id'], headers=headers(), json={
        'version': fruta['version'] + 1, 'reason': 'Tentar reativar', 'nome': 'Reativada'}).status_code == 404
    nova = post(operacao, 'frutas', {'nome': 'Fruta corrigida', 'temp_min_c': 1, 'temp_max_c': 3,
                  'umidade_min_pct': 80, 'umidade_max_pct': 90, 'fonte': 'teste'}, codigo=201)
    assert nova['id'] != fruta['id']


def test_migracao_cria_so_tabelas_novas_em_copia(tmp_path):
    origem = create_engine('sqlite:///' + str(tmp_path / 'origem-descartavel.db'))
    # Simula o esquema anterior, inclusive seus dados: nenhuma coluna precisa ser alterada.
    antigas = [t for t in Base.metadata.sorted_tables if t not in (ArquivoCadastro.__table__, EventoCadastro.__table__)]
    Base.metadata.create_all(origem, tables=antigas)
    with origem.begin() as conexao:
        conexao.execute(text("INSERT INTO empresas (id, nome, ativo) VALUES (1, 'Empresa preservada', 1)"))
    copia = create_engine('sqlite:///' + str(tmp_path / 'copia-migracao.db'))
    with origem.connect() as fonte, copia.connect() as destino:
        fonte.connection.driver_connection.backup(destino.connection.driver_connection)
    Base.metadata.create_all(copia)
    Base.metadata.create_all(copia)
    with copia.connect() as conexao:
        assert conexao.execute(text('SELECT nome FROM empresas WHERE id=1')).scalar_one() == 'Empresa preservada'
        assert conexao.exec_driver_sql('PRAGMA foreign_key_check').all() == []
    assert set(inspect(copia).get_table_names()) - set(inspect(origem).get_table_names()) == {
        'operacao_cadastros_arquivados', 'operacao_eventos_cadastro'}
    origem.dispose()
    copia.dispose()
