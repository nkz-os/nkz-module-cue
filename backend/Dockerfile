FROM python:3.11-alpine
LABEL org.opencontainers.image.source=https://github.com/nkz-os/nkz-module-cue

WORKDIR /app

COPY requirements.txt .

RUN apk add --no-cache --virtual .build-deps gcc musl-dev postgresql-dev \
    && pip install --no-cache-dir -r requirements.txt \
    && apk del .build-deps
RUN apk add --no-cache postgresql-client
# The campaign notebook PDF (WeasyPrint) loads Pango, GObject and HarfBuzz at run time, and needs a font to set text.
RUN apk add --no-cache pango harfbuzz-subset fontconfig font-dejavu

COPY app/ /app/app/

RUN adduser -D -u 1000 cue && chown -R cue:cue /app
USER cue

EXPOSE 5000

# rebuilt by CI trigger
CMD ["gunicorn", "-w", "1", "-b", "0.0.0.0:5000", "--timeout", "120", "--access-logfile", "-", "--error-logfile", "-", "app.cue_api:app"]
