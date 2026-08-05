#!/bin/bash
set -e

echo "🚀 Deploy no Oracle Cloud - E2.1.Micro + Oracle Linux 9 (Python)"
echo "================================================================="

# Verifica se esta na VM Oracle
if [ ! -f /etc/oracle-release ]; then
    echo "⚠️  Este script deve ser executado na VM do Oracle Cloud"
    exit 1
fi

# Atualiza sistema
echo "📦 Atualizando sistema..."
sudo dnf update -y

# Instala Docker se nao tiver
if ! command -v docker &> /dev/null; then
    echo "🐳 Instalando Docker..."
    sudo dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
    sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
    sudo systemctl enable --now docker
    sudo usermod -aG docker $USER
    echo "🔄 Faca logout e login novamente para o grupo docker funcionar"
    exit 0
fi

# Cria diretorio do projeto
PROJECT_DIR="$HOME/meu-bot-discord"
mkdir -p $PROJECT_DIR
cd $PROJECT_DIR

echo "📁 Diretorio do projeto: $PROJECT_DIR"

# Clona ou atualiza o repositorio
if [ -d .git ]; then
    echo "🔄 Atualizando repositorio..."
    git pull origin main
else
    echo "❌ Repositorio nao encontrado."
    echo "   Clone manualmente: git clone <seu-repo> $PROJECT_DIR"
    exit 1
fi

# Cria .env se nao existir
if [ ! -f .env ]; then
    echo "⚠️  Arquivo .env nao encontrado!"
    echo "   Crie o .env com: echo 'DISCORD_TOKEN=seu_token' > .env"
    exit 1
fi

# Cria pasta de dados persistente
mkdir -p data

# Build e deploy
echo "🔨 Buildando container..."
docker compose down 2>/dev/null || true
docker compose build --no-cache
docker compose up -d

# Aguarda inicializacao
sleep 5

# Verifica status
if docker compose ps | grep -q "Up"; then
    echo ""
    echo "✅ Bot deployado com sucesso!"
    echo ""
    echo "📋 Comandos uteis:"
    echo "   Logs:        docker compose logs -f bot"
    echo "   Restart:     docker compose restart bot"
    echo "   Stop:        docker compose down"
    echo "   Shell:       docker compose exec bot bash"
    echo "   DB:          docker compose exec bot python -c "import sqlite3; conn=sqlite3.connect('/app/data/library.db'); cursor=conn.cursor(); cursor.execute('SELECT * FROM answers'); print(cursor.fetchall())""
    echo "   Recursos:    docker stats discord-validation-bot"
else
    echo "❌ Falha no deploy. Verifique os logs:"
    docker compose logs bot
    exit 1
fi
