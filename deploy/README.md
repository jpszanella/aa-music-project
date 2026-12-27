# Hospedagem para testes fechados

O `Dockerfile` da raiz monta o app com o separador de bateria. Serve em qualquer hospedagem que rode
Docker com HTTPS na frente. O passo a passo é da [Railway](https://railway.com), que publica direto do
GitHub e dá para configurar pelo navegador do celular.

## Na Railway

1. Entre com o GitHub e assine o plano **Hobby** (US$ 5 por mês, com US$ 5 de uso incluído). O teste
   grátis para em 1 GB de memória, pouco para o separador.
2. **New Project**, **Deploy from GitHub repo**, `aa-music-project`. A primeira publicação falha: falta
   o convite.
3. No serviço, em **Variables**, crie `AA_DRUMS_INVITE` com um código longo, difícil de adivinhar.
4. Adicione um **Volume** ao serviço, montado em `/data`. Sem ele, contas e partituras somem a cada
   atualização.
5. Em **Settings**: **Networking**, **Generate Domain**, para ganhar o endereço com HTTPS. Em
   **Serverless**, ligue para o app dormir sem uso; a primeira visita depois disso espera alguns segundos.
6. Defina um limite de gasto em **Usage**, na conta.

Cada merge em `main` publica de novo.

## Variáveis

| Nome | Para quê |
|---|---|
| `AA_DRUMS_INVITE` | Código que contas novas digitam. Obrigatória. |
| `PORT` | Porta do app. A Railway preenche sozinha. |

## Cuidados

- O app confia em `X-Real-IP` e `X-Forwarded-Proto`. Só publique atrás de um proxy que sobrescreva os
  dois, como o da Railway. Nunca exponha a porta do contêiner direto na internet.
- Uma instância só: contas e partituras ficam em um disco, e o andamento das músicas, na memória.
- Sites como o YouTube costumam bloquear servidores. Envie o arquivo de áudio.
- Senha esquecida: `aa-drums reset-password E-MAIL --jobs-dir /data`, dentro do contêiner.
- Os pesos do HTDemucs não têm licença comercial clara. Resolva isso antes de cobrar pelo app.

## Testar no computador

```bash
docker build -t aa-drums .
docker run --rm -e AA_DRUMS_INVITE=teste -p 127.0.0.1:8000:8000 -v aa-data:/data aa-drums
```
