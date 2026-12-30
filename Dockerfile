FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN useradd --create-home --uid 10001 radar && mkdir /app/data && chown radar:radar /app/data
COPY --chown=radar:radar freelance_bot ./freelance_bot
COPY --chown=radar:radar web ./web
COPY --chown=radar:radar sources.json ./sources.json
USER radar
EXPOSE 8080
CMD ["python", "-m", "freelance_bot"]
