# Discord Bot - Python + Oracle Cloud Free Tier

## ⚙️ Especificacoes da VM

| Configuracao | Valor |
|--------------|-------|
| **Shape** | VM.Standard.E2.1.Micro |
| **OCPUs** | 1 |
| **RAM** | 1 GB |
| **SO** | Oracle Linux 9 |
| **Arquitetura** | AMD64 (x86_64) |
| **Linguagem** | Python 3.11 |

---

## 🚀 Guia Rapido de Deploy

### 1. Criar VM no Oracle Cloud

1. Acesse: https://cloud.oracle.com
2. Menu → **Compute → Instances → Create Instance**
3. Configuracao:
   - **Name**: `discord-bot-vm`
   - **Image**: `Oracle Linux 9`
   - **Shape**: `VM.Standard.E2.1.Micro`
   - **Boot Volume**: 50 GB
   - **Add SSH Keys**: Generate ou upload

### 2. Configurar rede

1. **Networking → VCN Wizard → Create VCN with Internet Connectivity**
2. Na VM: marcar **Public IPv4 address = Yes**

### 3. Conectar na VM

```bash
ssh -i ~/.ssh/sua-chave.pem opc@SEU_IP_PUBLICO
```

### 4. Instalar Docker

```bash
sudo dnf update -y
sudo dnf install -y git curl

sudo dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker $USER

# Logout e login de novo
exit
ssh -i ~/.ssh/sua-chave.pem opc@SEU_IP_PUBLICO
```

### 5. Clonar projeto

```bash
cd ~
git clone https://github.com/SEU_USUARIO/meu-bot-discord.git
cd meu-bot-discord
```

### 6. Configurar .env

```bash
echo "DISCORD_TOKEN=SEU_TOKEN_AQUI" > .env
```

### 7. Deploy

```bash
chmod +x deploy-oracle.sh
./deploy-oracle.sh
```

Ou manualmente:
```bash
docker compose up -d --build
docker compose logs -f bot
```

---

## 📊 Comandos uteis

| Comando | Descricao |
|---------|-----------|
| `docker compose logs -f bot` | Logs em tempo real |
| `docker compose restart bot` | Reiniciar bot |
| `docker compose down` | Parar bot |
| `docker compose exec bot bash` | Shell do container |
| `docker stats discord-validation-bot` | Monitorar recursos |

---

## 💾 Backup

```bash
chmod +x backup.sh
./backup.sh
```

Cron diario:
```bash
crontab -e
# Adicione:
0 3 * * * /home/opc/meu-bot-discord/backup.sh >> /home/opc/backups/backup.log 2>&1
```

---

## 🐍 Por que Python?

| Vantagem | Descricao |
|----------|-----------|
| **SQLite nativo** | `sqlite3` ja vem no Python, sem instalar nada |
| **Menor consumo de RAM** | Python + discord.py usa menos memoria que Node.js + discord.js |
| **Sem compilacao nativa** | Nao precisa de gcc/make para instalar dependencias |
| **Mais leve no E2.1.Micro** | 1GB RAM e suficiente para rodar confortavelmente |

---

## 🔧 Troubleshooting

### "Cannot connect to Docker daemon"
```bash
sudo usermod -aG docker $USER
# Faca logout e login de novo
```

### Bot nao aparece online
```bash
docker compose logs bot
# Verifique se o DISCORD_TOKEN esta correto no .env
```

### Sem espaco em disco
```bash
docker system prune -a -f --volumes
```
