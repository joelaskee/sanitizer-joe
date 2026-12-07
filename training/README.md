# Addestramento dei modelli SRH

## File
- `tassonomia_studi_professionali_v0.1.yaml` (versione 0.1.1): 36 categorie con definizioni, esempi, etichette
  (la prima è quella usata a inferenza, le altre servono da variazione in addestramento), azione per profilo.
- `srh_gen.py`: generazione dei dati sintetici.
  - `qwen`: genera testi modello con Qwen locale (vLLM, API OpenAI), con segnaposto `{CATEGORIA}` e span `<<CATEGORIA|testo>>`
  - `audit`: Qwen rilegge i testi modello contro le definizioni e scarta quelli errati
  - `build`: produce `data/train.jsonl` e `data/eval.jsonl` con valori finti ma validi (checksum di CF, P.IVA, IBAN, carte)
- `srh_train.py`: `prep`, `train`, `eval` (anche unione di due modelli con `A+B`), `diag`, `predict`.

## Comandi tipici (DGX Spark)
```
python srh_gen.py qwen  --tax tassonomia_studi_professionali_v0.1.yaml --url http://localhost:28002/v1 --model MODELLO --out data/templates_qwen.jsonl
python srh_gen.py audit --tax tassonomia_studi_professionali_v0.1.yaml --templates data/templates_qwen.jsonl --out data/audit.jsonl --url ... --model ...
python srh_gen.py build --tax tassonomia_studi_professionali_v0.1.yaml --out data --qwen data/templates_qwen.jsonl --audit data/audit.jsonl
python srh_train.py train --out runs/srh-v0.3 --bf16
python srh_train.py eval  --models runs/srh-v0.2/final,runs/srh-v0.3/final,runs/srh-v0.2/final+runs/srh-v0.3/final
```
Parametri usati: base `urchade/gliner_multi-v2.1`, lr 5e-6 (altri strati 1e-5), cosine, warmup 0.1, batch 16, bf16,
3.000 passi (circa 20 minuti), 3 copie del train con etichette variate (`--canonical-p 0.5`).

## Versioni
| | v0.2 | v0.3 |
|---|---|---|
| Testi modello | ~2.200 | ~2.540 |
| Esempi negativi (importi, comuni, date generiche, ruoli) | sì | sì |
| Tassonomia | 0.1 | 0.1.1 |
| Testi aggiuntivi salute / invalidità / riservato | no | +418 |
| Revisione automatica (audit) | no | sì (~10% scartati) |
| Copertura dei dati sensibili, soglia 0.5 | 92,4% | 91,6% |
| Falsi allarmi | 636 | 549 |

Unione v0.2 + v0.3: 94,4% a soglia 0.5, 95,7% a 0.4, 97,1% a 0.3 (dati di valutazione sintetici, 2.000 documenti).
I dati di addestramento sono generati solo con Qwen (Apache 2.0) sull'infrastruttura SRH.

## Modelli per l'app (download al primo avvio)
`pack_models.py` converte i modelli in fp16, aggiunge configurazione e tokenizer del modello di base per l'uso offline,
verifica il caricamento senza rete e crea gli archivi (`srh-v0.2.tar`, `srh-v0.3.tar`, `hf-base.tar`) più il manifest
`models.json`. Gli archivi vanno nel rilascio del repository privato dei modelli; l'app li scarica con un token in sola
lettura limitato a quel repository (`app/omissis/models_dl.py`), ne verifica l'impronta SHA-256 e li installa in
`~/Library/Application Support/Omissis/models`. Senza rete: archivi nella cartella `~/Downloads/omissis-modelli`.
