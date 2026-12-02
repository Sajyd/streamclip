# Phase 3 — Transcription / ASR

## Livré

- Découpage automatique en fenêtres ~5 min (`AnalysisWindow`) dès que les ticks
  d'ingestion franchissent une borne
- Job `AnalysisJob(kind=transcription)` + tâche queue `analysis.transcribe`
- Live path (analysis spot):
  - `whisper` — shared GPU spot (faster-whisper, word times)
  - fallback — Amazon Transcribe on the S3 segment (word times) when the GPU
    is cold or out of capacity
- API leftovers: `none` | `console` | `openai_compatible`
- Sans segment audio : job/window en `skipped` avec `no_media_segment` (honnête)
- Drain serverless des tâches `analysis` après un tick MediaMTX

## Pas encore

- Diarisation hors Transcribe
- `LIVE_PROCESSING_AVAILABLE` reste `false`

## Activation ASR réel (live)

```bash
ASR_PROVIDER=whisper
# ASR_MODEL=Systran/faster-whisper-large-v3-turbo
# Shared GPU; Transcribe fallback uses S3_BUCKET + ingest IAM (no extra key).
```

Les appels Transcribe ne partent que si le segment est déjà sur S3. Sans média,
les jobs restent `skipped` jusqu'à la phase buffer.
