[yttrans](https://github.com/sphynkx/yttrans) is supplemental service for [yurtube app](https://github.com/sphynkx/yurtube), based on gRPC+protobuf. It generates translations of captions on many different languages.

Currently service supports next translation services and models:
* __Google__ __Translate__ web-service (default) - simplest variant without any hardware requirements, useful for initial tests only. 105 langs.
* __M2M100__ __418M__ lang model from Facebook (~100 langs, [huggingface page](https://huggingface.co/facebook/m2m100_418M))
* __NLLB-200__ lang model from Facebook (~200 langs, [huggingface page](https://huggingface.co/facebook/nllb-200-distilled-600M))
* __MADLAB-400__ lang models from google (455 langs, [madlad400-10b-mt](https://huggingface.co/google/madlad400-10b-mt), [madlad400-3b-mt](https://huggingface.co/google/madlad400-3b-mt))
* __mBART-50__ lang model from Google (52 langs, [huggingface page](https://huggingface.co/facebook/mbart-large-50-many-to-many-mmt))
Best quality has __NLLB-200__ model..


## Install and configure.
Download service from repository and install:
```bash
cd /opt
git clone https://github.com/sphynkx/yttrans
cd yttrans
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r install/requirements.txt
deactivate
cp install/.env.example .env
```
Optionally - configure `.env` with your options, for example:
```conf
## This IP will send as service IP
YTTRANS_HOST=192.168.7.20
YTTRANS_PORT=9095

## IP of yurtube app, or 127.0.0.1,  or 0.0.0.0 for any
YTTRANS_BIND_HOST=0.0.0.0
YTTRANS_BIND_PORT=9095

# Optional auth. If empty - auth disabled.
AUTH_TOKEN=XXXXXXXXX

LOG_LEVEL=info

BUILD_HASH=dev
BUILD_TIME=2026-01-01T00:00:00Z


## Langs amount to handle simultaneously
JOB_LANG_PARALLELISM=4


## Switch bettween providers, working with different translation models/services (default is `googleweb`)
#YTTRANS_ENGINE=googleweb
#YTTRANS_ENGINE=fbm2m100
YTTRANS_ENGINE=fbnllb200d600m
#YTTRANS_ENGINE=madlad400
#YTTRANS_ENGINE=mbart50


# YTTRANS_LANGS=en,ru,uk,de # Force limit lang list. All langs if empty.
YTTRANS_LANGS=""
YTTRANS_TIMEOUT_SEC=60
YTTRANS_MAX_PARALLEL=2
YTTRANS_QUEUE_REDIS_URL=redis://localhost:6379/0
YTTRANS_MAXTOTALCHARS=4000



## Translation providers

# Params for googleweb provider
GOOGLEWEB_ORDER=googletrans,deep
GOOGLEWEB_QPS=2
GOOGLEWEB_TIMEOUT_SEC=10
GOOGLEWEB_RETRY_ATTEMPTS=3
GOOGLEWEB_RETRY_BACKOFF_SEC=30
GOOGLEWEB_MAX_CONCURRENCY=1


# Params for fbm2m100 provider
FBM2M100_MODEL=facebook/m2m100_418M
MADLAD400_DEVICE=cuda:0
##FBM2M100_DEVICE=cpu
FBM2M100_NUM_BEAMS=1
FBM2M100_MAX_NEW_TOKENS=128
# FBM2M100_TORCH_THREADS=4
FBM2M100_WARMUP=1
FBM2M100_MAX_INPUT_TOKENS=1024
FBM2M100_BATCH_SIZE=8
FBM2M100_MAX_CONCURRENCY=1


# Params for fbnllb200d600m provider
FBNLLB200D600M_WARMUP=1
FBNLLB200D600M_BATCH_SIZE=8
FBNLLB200D600M_NUM_BEAMS=1
FBNLLB200D600M_MAX_NEW_TOKENS=128
FBNLLB200D600M_MAX_INPUT_TOKENS=1024
# FBNLLB200D600M_TORCH_THREADS=4
FBNLLB200D600M_MAX_CONCURRENCY=1


# Params for madlad400 provider
MADLAD400_MODEL=google/madlad400-10b-mt
##MADLAD400_MODEL=google/madlad400-3b-mt
MADLAD400_DEVICE=cuda:0
##MADLAD400_DEVICE=cpu
MADLAD400_MAX_CONCURRENCY=1
MADLAD400_BATCH_SIZE=1
MADLAD400_MAX_INPUT_TOKENS=512
MADLAD400_MAX_NEW_TOKENS=256
MADLAD400_NUM_BEAMS=1


# Params for mbart50 provider
MBART50_MODEL=facebook/mbart-large-50-many-to-many-mmt
MADLAD400_DEVICE=cuda:0
##MBART50_DEVICE=cpu
MBART50_TORCH_THREADS=4
MBART50_BATCH_SIZE=1
MBART50_MAX_INPUT_TOKENS=512
MBART50_MAX_NEW_TOKENS=256
MBART50_NUM_BEAMS=1
MBART50_MAX_CONCURRENCY=1

```

Install Redis:
```bash
dnf -y install redis
systemctl enable --now redis
```

Make sure that proto-file `proto/yttrans.proto` is same as in `yutrube` installation. If changes are made - it need to regenerate by commands:
```bash
cd proto
./gen_proto.sh
cd ..
```


### Manual run
Run service manually first time to initiate downloading of big model files:
```bash
cd /opt/yttrans
./run.sh
```


### Systemd Service
Configure and run as systemd service.
```bash
cp install/yttrans.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now yttrans
journalctl -u yttrans -f
```


### Running on a remote host (behind nginx)
yttrans can run outside the local network of the application (for example on the same host as `ytcms`). The application
talks to it through an nginx TLS gRPC proxy; yttrans itself stays on `127.0.0.1` and is not visible from the internet.
Captions are sent in the request itself and translations come back in the reply, so no storage access is needed.

1. `.env` on the yttrans host: `YTTRANS_BIND_HOST=127.0.0.1`, `YTTRANS_BIND_PORT=9095`, a real `AUTH_TOKEN`.
   Optionally `YTTRANS_HOST` / `YTTRANS_PORT` - the public name and nginx port that are shown in the application.
2. nginx on that host: `install/nginx/yttrans_grpc.conf` (own port, own `server` block, source IP allow list).
3. In the application: `YTTRANS_SERVERS=grpcs://host.example.org:8444@TOKEN` (the same token as `AUTH_TOKEN`).
   A custom CA for the certificate can be set with `YTTRANS_TLS_CA_FILE`.

With `AUTH_TOKEN` set, `grpcurl` calls need the header: `grpcurl -H "authorization: Bearer TOKEN" ...`.


### Speaker colouring
Captions made by `ytcms` may contain speaker spans (`<c.spk1>text</c>`, also `<v Name>text</v>`). They are cut off before the text
goes to the translation model and put back around the translated text, so translated captions keep the speaker colours.
A line that consists only of such tags is not sent to the translator.


### Docker install
Make sure that you have `/opt/yttrans/.env`. Otherwise copy it from `/opt/yttrans/install/.env.example`. Then:
```bash
cd /opt/yttrans/install/docker
docker-compose up -d --build
```
In case of configuring with `fbm2m100` provider recommended to send translation task:
```bash
grpcurl -plaintext 127.0.0.1:9095 yttrans.v1.Translator/ListLanguages
grpcurl -plaintext -d '{"video_id":"XXXXXXXXXXXX","src_vtt":"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHello\n","src_lang":"en","target_langs":["ru","de","es","bg"]}' 127.0.0.1:9095 yttrans.v1.Translator/SubmitTranslate
```
This command initiates download of big model files and load model into memory.


### Google Web provider
Provider `googleweb` uses [Google Translate](https://translate.google.com/) service. Configured as default. Supports about 100 langs but may break on big texts and many requests. Recommended for test purposes only.


### Configure provider with M2M100 model
Provider `fbm2m100` works with model `M2M100 418M` from Facebook. This model supports about 100 langs. See details on its [huggingface page](https://huggingface.co/facebook/m2m100_418M).

In `.env` set appropriate provider to `YTTRANS_ENGINE` and add specific params:
```conf
YTTRANS_ENGINE=fbm2m100

# Params for fbm2m100 provider
FBM2M100_MODEL=facebook/m2m100_418M
FBM2M100_DEVICE=cpu
FBM2M100_NUM_BEAMS=1
FBM2M100_MAX_NEW_TOKENS=128
# FBM2M100_TORCH_THREADS=4
FBM2M100_WARMUP=1
FBM2M100_MAX_INPUT_TOKENS=1024
FBM2M100_BATCH_SIZE=8
FBM2M100_MAX_CONCURRENCY=1
```
To parallel handle several langs - edit `FBM2M100_MAX_CONCURRENCY`.

Restart service or docker container:
```bash
docker-compose restart yttrans
```
or, in case of `.env` modifications:
```bash
docker-compose up -d --force-recreate yttrans
```
Check list of available languages and engine name:
```bash
grpcurl -plaintext 127.0.0.1:9095 yttrans.v1.Translator/ListLanguages
```
It is recommended to run this command - it will help the model fit into memory faster.


### Configure provider with NLLB-200 model
Provider `fbnllb200d600m` supports translation using __NLLB-200__ __distilled__ __600M__ model from Facebook. Details about model see on its [huggingface page](https://huggingface.co/facebook/nllb-200-distilled-600M). Model supports about 200 languages. Configuration is analogical. In `.env` set appropriate provider to `YTTRANS_ENGINE` and add specific params:
```conf
YTTRANS_ENGINE=fbm2m100

# Params for fbnllb200d600m provider
FBNLLB200D600M_WARMUP=1
FBNLLB200D600M_BATCH_SIZE=8
FBNLLB200D600M_NUM_BEAMS=1
FBNLLB200D600M_MAX_NEW_TOKENS=128
FBNLLB200D600M_MAX_INPUT_TOKENS=1024
# FBNLLB200D600M_TORCH_THREADS=4
FBNLLB200D600M_MAX_CONCURRENCY=1
```
To parallel handle several langs - edit `FBNLLB200D600M_MAX_CONCURRENCY`.

Restart service or docker container:
```bash
docker-compose restart yttrans
```
or, in case of `.env` modifications:
```bash
docker-compose up -d --force-recreate yttrans
```
Check list of available languages and engine name:
```bash
grpcurl -plaintext 127.0.0.1:9095 yttrans.v1.Translator/ListLanguages
```
It is recommended to run this command - it will help the model fit into memory faster.


### Configure provider with MADLAD-400 models
Provider `madlad400` supports translation using __MADLAD-400__ __10B__ __MT__ or __MADLAD-400__ __3B__ __MT__ models from Facebook. Details about model see on its huggingface pages: [MADLAD-400 10B MT](https://huggingface.co/google/madlad400-10b-mt), [MADLAD-400 3B MT](https://huggingface.co/google/madlad400-3b-mt). Model supports 455 languages, but has worsk quality then previous model. Configuration is analogical. In `.env` set appropriate provider to `YTTRANS_ENGINE`, choose one of model variants and add specific params:
```conf
YTTRANS_ENGINE=madlad400

# Params for madlad400 provider
MADLAD400_MODEL=google/madlad400-10b-mt
##MADLAD400_MODEL=google/madlad400-3b-mt
MADLAD400_DEVICE=cuda:0
##MADLAD400_DEVICE=cpu
MADLAD400_MAX_CONCURRENCY=1
MADLAD400_BATCH_SIZE=1
MADLAD400_MAX_INPUT_TOKENS=512
MADLAD400_MAX_NEW_TOKENS=256
MADLAD400_NUM_BEAMS=1
```
To parallel handle several langs - edit `MADLAD400_MAX_CONCURRENCY`.

Restart service or docker container:
```bash
docker-compose restart yttrans
```
or, in case of `.env` modifications:
```bash
docker-compose up -d --force-recreate yttrans
```
Check list of available languages and engine name:
```bash
grpcurl -plaintext 127.0.0.1:9095 yttrans.v1.Translator/ListLanguages
```
It is recommended to run this command - it will help the model fit into memory faster.


### Configure provider with mBART-50 model
Provider `mbart50` supports translation using __mbart-large-50-many-to-many-mmt__ model from Google. Details about model see on its [huggingface page](https://huggingface.co/facebook/mbart-large-50-many-to-many-mmt). Model supports 52 languages. Configuration is analogical. In `.env` set appropriate provider to `YTTRANS_ENGINE` and add specific params:
```conf
YTTRANS_ENGINE=mbart50

# Params for mbart50 provider
MBART50_MODEL=facebook/mbart-large-50-many-to-many-mmt
MADLAD400_DEVICE=cuda:0
##MBART50_DEVICE=cpu
MBART50_TORCH_THREADS=4
MBART50_BATCH_SIZE=1
MBART50_MAX_INPUT_TOKENS=512
MBART50_MAX_NEW_TOKENS=256
MBART50_NUM_BEAMS=1
MBART50_MAX_CONCURRENCY=1

```
To parallel handle several langs - edit `MBART50_MAX_CONCURRENCY`.

Restart service or docker container:
```bash
docker-compose restart yttrans
```
or, in case of `.env` modifications:
```bash
docker-compose up -d --force-recreate yttrans
```
Check list of available languages and engine name:
```bash
grpcurl -plaintext 127.0.0.1:9095 yttrans.v1.Translator/ListLanguages
```
It is recommended to run this command - it will help the model fit into memory faster.

__Note:__ Model cannot define source language and need to set source lang manually (on app side). Also model has bad quality and supports few langs. Not recommended to use. This provider has been left for experiments only.


## Job management

Jobs live in Redis. To see, stop and remove them (run from the yttrans directory, the service may be running):

```
python -m utils.jobs_cli list [--all]          # active jobs; --all adds finished ones. * = stale (RUNNING without progress), ! = cancel requested
python -m utils.jobs_cli show JOB_ID
python -m utils.jobs_cli cancel JOB_ID ...     # or: cancel --all ; a running job stops within a few seconds
python -m utils.jobs_cli delete JOB_ID ...     # job + its result data (active jobs: cancel first, or --force)
python -m utils.jobs_cli purge [--older-hours N]   # delete all finished jobs
```

At start the service marks the jobs that were RUNNING in the previous process as failed. Finished jobs are removed from Redis by themselves
after `YTTRANS_JOB_TTL_SEC` (7 days). With `YTTRANS_MAX_PARALLEL=1` jobs run one after another (recommended on a CPU-only machine).

## Test and usage
Health check/show methods via reflections:
```bash
dnf -y install grpcurl
grpcurl -plaintext 127.0.0.1:9095 list
grpcurl -plaintext 127.0.0.1:9095 describe yttrans.v1.Translator
```

Descriptions:
```bash
grpcurl -plaintext 127.0.0.1:9095 describe yttrans.v1.Translator
grpcurl -plaintext 127.0.0.1:9095 describe grpc.health.v1.Info
```

List of available languages:
```bash
grpcurl -plaintext 127.0.0.1:9095 yttrans.v1.Translator/ListLanguages
```

Manual request and receive `JOB_ID`:
```bash
grpcurl -plaintext -d '{"video_id":"RsnV6dlw1nR8","src_vtt":"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHello\n","src_lang":"en","target_langs":["ru","de"],"options":{"engine":"google"}}' 127.0.0.1:9095 yttrans.v1.Translator/SubmitTranslate
```

Get request status:
```bash
grpcurl -plaintext -d '{"job_id":"<JOB_ID>"}' 127.0.0.1:9095 yttrans.v1.Translator/GetStatus
```

Get translated result:
```bash
grpcurl -plaintext -d '{"job_id":"<JOB_ID>"}' 127.0.0.1:9095 yttrans.v1.Translator/GetResult
```
## Inline markup in subtitles

Cue text may contain `<b> <i> <u> <s> <sub> <sup> <a href="...">`, Unicode sub/superscripts (`C₈`, `x²`) and emoji.
Translation models drop or normalise these, so `utils/markup_ut.py` protects them around the translator:
words with sub/superscripts are sent as plain ASCII (`C8-C12`) and put back after translation; inline tags are
kept only if they come back intact and properly nested (otherwise the tags of that line are removed); emoji at the
ends of a line are cut off and re-attached, emoji lost in the middle are appended to the end of the line.
Cues with markup are not glued with their neighbours. No settings; text without markup is not touched.
Also kept intact: `<font color size>`, `<span>` and `style`/`title` attributes (the player allows only a safe subset of CSS).
