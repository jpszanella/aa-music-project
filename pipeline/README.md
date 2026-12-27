# aa-drums (Phase 1 Pipeline)

Local AI drum transcription pipeline: converts audio tracks into PAS-standard MusicXML drum sheets, General MIDI (Channel 10), and a drift-free `sync_map.json`.

## Setup

```bash
cd pipeline
uv sync --extra dev
```

To enable HTDemucs source separation (`drums.wav` + `drumless.wav`):

```bash
uv sync --extra separation --extra dev
```

## Usage

Full song (with HTDemucs separation):

```bash
uv run aa-drums transcribe path/to/song.mp3 -o output/song
```

Already-isolated drum track (fast local test):

```bash
uv run aa-drums transcribe path/to/drums.wav --skip-separation -o output/drums
```

## Tests & Lint

```bash
uv run pytest
uv run ruff check .
```

## Contas e trilhas de estudo

Sem conta, o app funciona como antes e as partituras somem em 24 h. Com conta, elas ficam numa
biblioteca privada (até 20) e a aba Praticar monta o treino do dia.

```bash
uv run aa-drums serve --require-login --invite CODIGO     # teste fechado
uv run aa-drums reset-password pessoa@exemplo.com         # quem esqueceu a senha
```

- Tudo fica em `accounts.db`, um SQLite dentro de `--jobs-dir`. Faça cópia da pasta inteira.
- Senhas são guardadas com scrypt e sessões, só como hash. Na internet, publique atrás de HTTPS.
- Ainda não há envio de e-mail: o endereço não é confirmado, e a senha nova sai pelo comando acima.

Para colocar na internet, veja [deploy/README.md](../deploy/README.md).

As regras do treino estão em `src/aa_drums/trails.py`, em linguagem simples: duas vezes limpo sobe
5 BPM, "ainda não" desce 10%, e um exercício concluído volta depois de uma semana. O avanço vem do que
a pessoa marca; o app não ouve o aluno. Os números são ponto de partida, a validar com professores.
A trilha de uma música escolhe os 3 compassos mais difíceis (densidade, bumbo rápido, compasso
ímpar, bumbo fora do prato, viradas) e depende da partitura estar certa.

## Motor de transcrição

`--engine auto` (padrão) usa o modelo neural quando a entrada é bateria isolada
(`--skip-separation`) ou o stem do HTDemucs. Só com a separação HPSS, usa as regras espectrais,
que se saem melhor com outros instrumentos vazando. Force com `--engine neural|spectral`.

F1 por instrumento (0 a 1, tolerância de 50 ms) em gravações que o modelo não viu:

| Conjunto de teste | Espectral | Neural |
|---|---|---|
| Groove (45 faixas, bateria isolada) | 0,69 | 0,95 |
| E-GMD (45 faixas, kits variados) | 0,60 | 0,78 |

Com acompanhamento sintético somado à bateria, sem HTDemucs, o neural fica em 0,40 a 0,49 e o
espectral em 0,57 a 0,63.

### Músicas reais, do áudio à partitura

23 gravações com banda do [MDB Drums](https://github.com/CarlSouthall/MDBDrums) (CC BY-NC-SA 4.0,
usado só para medir). "Partitura" é o F1 das notas já na grade; "correções", as notas sobrando ou
faltando por compasso, de 10,9 em média; "compasso", a mediana do F1 do começo de cada compasso.

| Entrada | Detecção | Partitura | Correções | Compasso |
|---|---|---|---|---|
| Mix, HPSS (padrão sem HTDemucs) | 0,54 | 0,47 | 12,5 | 0,75 |
| Mix, HTDemucs | 0,75 | 0,70 | 7,1 | 0,97 |
| Bateria do estúdio (separador perfeito) | 0,85 | 0,77 | 5,3 | 0,94 |

12 das 23 músicas estão no MUSDB18, com que o HTDemucs foi treinado. Nas outras 11, 8 delas de
jazz, a partitura com HTDemucs fica em 0,63. Fora do jazz (15 músicas) fica em 0,80; no jazz, 0,61.

```bash
uv run python training/evaluate_songs.py "PASTA/MDB Drums" resultado.json --routes mix-hpss studio
```

```bash
uv run python training/fetch_data.py gmd test /tmp/gmd-test --max-hours 0.5
uv run aa-drums evaluate /tmp/gmd-test --engine neural
```

## Treino do modelo

CRNN exportada para ONNX (1,5 MB), 2100 passos em 4 CPUs (75 minutos), com cerca de 12 h de
áudio. Precisa de `torch` e `onnx`, fora das dependências do projeto.

```bash
uv run python training/prepare.py PASTA_DE_PARES dados.npz
python training/train.py drums.onnx validacao.npz dados.npz
uv run python training/tune.py drums.onnx PASTA_DE_VALIDACAO
```

Dados: [Groove MIDI Dataset](https://magenta.tensorflow.org/datasets/groove) e
[E-GMD](https://magenta.tensorflow.org/datasets/e-gmd), do Google Magenta, licença
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Os pesos em
`src/aa_drums/weights/` foram treinados com eles.

## Compassos compostos e mudanças de compasso

```bash
uv run aa-drums transcribe musica.mp3 --meter 7/8                    # um só compasso
uv run aa-drums transcribe musica.mp3 --meter "7/8x16,4/4x2,7/8x8"   # mapa; o último se repete
uv run aa-drums transcribe musica.mp3 --meter auto:7/8,4/4           # detecta entre esses
uv run aa-drums transcribe musica.mp3 --meter auto                   # detecta (rascunho)
```

Sem `--meter`, a grade continua sendo 4/4. Denominadores aceitos: 4 e 8. O campo
`meter_map` do `report.json` mostra o mapa usado, na mesma sintaxe, para corrigir e rodar de novo.
`--bpm-hint` é sempre em semínimas (colcheia = 164 equivale a `--bpm-hint 82`).

Teste com 56 compassos alternando 7/8 e 4/4, montados com amostras de bateria reais
(compassos com começo e fórmula corretos):

| Cenário | `auto` | `auto:7/8,4/4` | mapa informado |
|---|---|---|---|
| Kits vistos no treino | 55 | 56 | 56 |
| Kits não vistos, andamento oscilando | 22 | 27 | 56 |
| Idem, com acompanhamento | 10 | 15 | 55 |

Os parâmetros do detector automático foram ajustados com esse mesmo material, então trate
esses números como otimistas. Em 12 gravações reais do Groove com um único compasso (3/4, 5/4,
5/8, 6/8), o `auto` achou o tamanho do compasso em 12; 6/8 aparece como 3/4.

Ainda não são representados: acentos (e as notas fantasma).

## Fusas, tercinas e flams

```bash
uv run aa-drums transcribe musica.mp3 --subdivision 32
```

A grade padrão continua em semicolcheias. Com `--subdivision 32` (na web: Mais opções, "Fusas e tercinas")
cada meio tempo pode virar fusa ou tercina de semicolcheia, e cada tempo, tercina de colcheia.
Só caixa e tons recebem fusas: em chimbal, pratos e bumbo, dois toques tão próximos quase sempre
são o mesmo toque detectado duas vezes.

Tempos com a figura exata, em áudio montado com amostras de bateria:

| Figura | Kit visto no treino | Kit não visto |
|---|---|---|
| Semicolcheias | 79/79 | 67/79 |
| Fusas | 37/38 | 18/38 |
| Tercinas de colcheia | 35/38 | 23/38 |
| Sextinas | 31/31 | 26/31 |

Com kit não visto, a grade fina também pode inventar figuras: no teste de compassos mistos, a
nota de posição caiu de 0,88 para 0,84. Use quando a música realmente tiver essas figuras.

Flams aparecem como apogiatura em qualquer grade, mas o modelo raramente separa os dois toques:
menos de 1 em cada 10 é encontrado. Revise essas passagens à mão.

## Interface web

`uv run aa-drums serve` abre um fluxo em três passos: escolher a música, responder duas perguntas
(o que toca no áudio e qual é o compasso) e receber a partitura com o player. Se algo sair errado,
os botões ao lado da partitura voltam direto ao ajuste certo e geram de novo sem reenviar o áudio.

Cada compasso também é desenhado como figura: o tempo dá uma volta no círculo e cada instrumento
vira um polígono, com os intervalos entre os toques (`3 + 3 + 2`). `E(3,8)` marca os ritmos
euclidianos, em que 3 toques se espalham da forma mais uniforme possível em 8 posições. A ideia vem
de Godfried Toussaint (*The Geometry of Musical Rhythm*) e do Groove Pizza, da NYU.
O metrônomo clica em cada nota transcrita, com a altura indicando o instrumento: bumbo 800 Hz,
caixa 1100 Hz, tons 1400 Hz e pratos 2000 Hz. No player ele toca junto com a música ou sozinho, o
que ajuda a conferir a partitura de ouvido.

As fontes Jost e STIX Two acompanham o app sob a licença OFL.
