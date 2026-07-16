---

# 🐳 FRIDA 2026 - Dev Container Environment

Este diretório contém a infraestrutura completa de desenvolvimento baseada em contêineres para o back-end do projeto FRIDA 2026. Utilizando a extensão **Dev Containers** do VS Code, este ambiente garante que qualquer desenvolvedor tenha as ferramentas, extensões e o banco de dados configurados de forma idêntica e automática.

A imagem base do ambiente utiliza o `python:3.13-slim-bookworm`. Além disso, o ambiente conta com ferramentas pré-instaladas, como `curl`, `vim`, `netcat-openbsd` e `git`.

## 🧠 Como a infra funciona?

Aqui estão os conceitos fundamentais para não ficar perdido:

* **O Espelhamento (Volumes):** No arquivo `docker-compose.yml`, usamos a instrução `volumes: - ..:/app:cached`. Isso significa que a pasta do projeto no seu Windows/Mac está **espelhada** em tempo real para dentro da pasta `/app` do Linux virtual (contêiner). Você não precisa "recompilar" o contêiner ao salvar um arquivo de código Python; salvou no seu PC, a alteração aparece instantaneamente lá dentro.


* **Isolamento Total:** As bibliotecas Python que o projeto precisa (FastAPI, Celery, etc.) não são instaladas no seu computador físico. Elas vivem dentro do contêiner, no caminho `/app/.venv`. O seu computador continua limpo.


* **Orquestração:** Os serviços dependem uns dos outros. A nossa API (`web_app`) e os trabalhadores em segundo plano (`worker_small`, `worker_large`) estão configurados com o parâmetro `depends_on`, o que garante que eles só tentarão iniciar *depois* que o banco de dados PostgreSQL, o Redis e o RabbitMQ já estiverem prontos e rodando.



## 🛠️ Ferramentas e Configurações Automáticas

Ao abrir este projeto no Dev Container, o VS Code instalará automaticamente uma série de extensões voltadas para produtividade, qualidade de código e análise de dados:

* **Qualidade de Código:** O projeto utiliza o formato *Black* (`ms-python.black-formatter`) para padronização no momento em que o arquivo é salvo e o *Ruff* (`charliermarsh.ruff`) configurado como servidor nativo para um linting ultra-rápido. As regras do Ruff são baseadas no arquivo `pyproject.toml`, com limite de 88 caracteres por linha e validação das regras `E` e `F`.


* **Produtividade & IA:** Integração nativa com o GitHub Copilot, Copilot Chat e GitLens. O Copilot está configurado para fornecer sugestões da próxima edição lógica e o GitLens utiliza o modelo padrão do Copilot para suas análises.


* **Data Science:** Ferramentas integradas como Jupyter, Rainbow CSV e Data Wrangler facilitam a manipulação de arquivos de dados grandes (.csv) e a criação de notebooks iterativos.


* **Conforto Visual:** Configurações otimizadas para monitores ultrawide, incluindo o tema *One Dark Modern*, guias visuais em 88 e 120 caracteres, e a fonte configurada para suportar *ligatures*.



## 🏗️ Arquitetura dos Contêineres

O arquivo `docker-compose.yml` sobe uma arquitetura de microsserviços completa para suportar a aplicação:

* **`web_app` (Porta 8000):** O contêiner principal onde o VS Code se conecta e o código-fonte é manipulado.


* **`postgres` (Porta 5432):** Banco de dados relacional PostgreSQL 17 utilizando um volume persistente (`postgres_dev_data`). *(Os dados não são perdidos ao desligar o contêiner).*


* **`redis` (Porta 6379):** Banco de dados em memória, operando como *backend* de resultados para o Celery.


* **`rabbitmq` (Portas 5672 e 15672):** *Message broker* responsável pelo enfileiramento das tarefas.


* **`worker_small`:** Trabalhador do Celery (com concorrência de 4) dedicado à fila `small_datasets`.


* **`worker_large`:** Trabalhador do Celery (com concorrência de 2) dedicado à fila `large_datasets`.


* **`flower` (Porta 5555):** Interface gráfica para monitoramento em tempo real das filas e tarefas do Celery.



## 🗄️ Banco de Dados e Arquivos (CSVs e Imagens)

Para agilizar o desenvolvimento, o ambiente gerencia dados de forma estruturada:

* **Estrutura do Banco de Dados:** A criação das tabelas **não é mágica**, ela é feita pela ferramenta **Alembic**. Durante a configuração do projeto, executar o comando `alembic upgrade head` aplicará todas as migrações mais recentes, criando a estrutura do banco PostgreSQL automaticamente. *(Nota: Para popular o banco com dados iniciais/falsos de teste, você deverá rodar o script de seed padrão da aplicação após as migrações).*


* **Arquivos CSV e Datasets:** Devido ao mapeamento de volumes do Docker, todos os uploads de arquivos CSV feitos pela aplicação durante o desenvolvimento são armazenados localmente e persistem na pasta dedicada a datasets do projeto (por exemplo, na estrutura local mapeada pelo volume `/app`).


* **Imagens de Capa:** As capas geradas ou feito upload para representar os datasets também são salvas diretamente no seu sistema de arquivos mapeado, permitindo que você as visualize e gerencie diretamente pelo Explorador de Arquivos do VS Code.

## 🚀 Como Subir o Ambiente (Start Automático)

1. Abra a pasta raiz do projeto FRIDA 2026 no VS Code.
2. Crie seu arquivo de ambiente local copiando o exemplo: `cp .env.example .env`. *(Faça isso antes de subir o contêiner para o banco de dados já ler as credenciais corretas).*
3. Pressione `Ctrl + Shift + P` para abrir a paleta de comandos.
4. Digite e selecione: **`Dev Containers: Reopen in Container`** (ou `Rebuild Container` se já estiver dentro dele e quiser atualizar as configurações).
5. **A Mágica dos Bastidores (Zero Setup):**
   * O VS Code fará o build da imagem do Python 3.13 e fará o download do gerenciador `uv`.
   * O comando de pós-criação será ativado e executará três etapas de forma autônoma:
     1. `uv sync --group dev`: Instala todas as dependências na pasta `.venv`.
     2. `alembic upgrade head`: Cria as tabelas e a estrutura do banco PostgreSQL.
     3. `python [script_de_seed]`: Popula o banco com os dados iniciais e falsos para desenvolvimento.
   * Os contêineres dos *workers* do Celery aguardarão a finalização dessas etapas para iniciarem de forma segura.

## 💻 Como Rodar o Projeto

Como o banco de dados já foi migrado e populado automaticamente na criação do contêiner, o seu único trabalho é ligar o servidor da API.

O contêiner `web_app` inicia "dormindo" (através de um loop infinito) para manter o ambiente vivo para o VS Code e te dar controle total. Para iniciar a API:

1. Abra o terminal integrado do VS Code (que já estará na pasta `/app`).
2. Execute o servidor de desenvolvimento:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --reload

*(O projeto já está configurado para o recurso de Hot Reload no salvamento)*.



## 🛑 Como Descer o Ambiente (Stop)

O ambiente foi programado para **autodesligamento**.

Graças à configuração `"shutdownAction": "stopCompose"` inserida no `devcontainer.json`, **basta você fechar a janela do VS Code**. Ao fazer isso, o VS Code automaticamente envia o comando para parar o banco de dados, os workers, o Redis e a API, liberando toda a memória RAM do seu computador instantaneamente.

Se preferir desligar via linha de comando no terminal da sua máquina (fora do VS Code):

```bash
docker compose -f .devcontainer/docker-compose.yml down

```

## 🧪 Testes

Os testes da aplicação utilizam `pytest`. O suporte ao `pytest` já está pré-configurado e ativado no painel de testes (Test Explorer) da barra lateral do VS Code para o diretório `tests/`.

* **Executando via Terminal:**
```bash
pytest

```


*(O terminal já estará integrado ao ambiente virtual com todas as dependências de teste instaladas pelo `uv`)*.



## 🌐 Endereços Úteis

Com os contêineres rodando, você pode acessar as seguintes ferramentas localmente através do seu navegador:

* **Documentação da API (Swagger/OpenAPI):** [http://localhost:8000/docs](http://localhost:8000/docs)

* **Painel do RabbitMQ:** [http://localhost:15672](http://localhost:15672)

* **Monitor do Celery (Flower):** [http://localhost:5555](http://localhost:5555)