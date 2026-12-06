# Semantic retrieval and cited answers

## 1. Local embeddings

Choose **Semantic + keyword** in the workspace. TraceGraph embeds the question and the eligible passages with MinishLab Potion Base 2M, ranks them by cosine similarity, and combines those ranks with SQLite full-text search. Eligibility still follows the workspace, document version, date and service filters. It computes the learned embeddings from stored passages at query time, so previous uploads need no migration or reindex. The Docker image contains the checksum-pinned model files and performs embedding inference locally. [Potion Base 2M model card](https://huggingface.co/minishlab/potion-base-2M)

For a native Python process, install the pinned runtime requirements and set `TRACEGRAPH_EMBEDDER_DIR` to a local directory containing the model's `config.json`, `tokenizer.json` and `model.safetensors`. The other retrieval modes use the existing indexes.

## 2. Free Groq answers

1. Create a GroqCloud Free account and enable Zero Data Retention in its Data Controls before enabling it for real documents. [Groq billing](https://console.groq.com/docs/billing-faqs) · [Groq data controls](https://console.groq.com/docs/your-data)
2. Create an API key. Save it as the server secret `GROQ_API_KEY`, and set `TRACEGRAPH_GROQ_WORKSPACES` to the comma-separated workspace names you authorize for outbound answers. For Railway, set both variables on the TraceGraph service.
3. Connect to an enabled workspace and choose **Ask Groq** for a question. Normal search uses the local indexes. The answer request sends the question and up to six retrieved passages to Groq, without their document IDs, source titles, upload files or workspace identities.
4. Open the citation to inspect the source page, lines and version. The application validates model-selected line ranges against the retrieved passages, then copies the exact selected text. An empty or invalid selection yields an abstention. The model can select an irrelevant passage or overlook useful evidence, so inspect the source when a decision depends on it.

The answer endpoint uses `openai/gpt-oss-20b` and requires `send_to_groq: true` on each authenticated request. `TRACEGRAPH_ANSWERS_PER_MINUTE` defaults to five provider attempts per API process. Groq applies its own free quotas. Answer text is returned to the caller and isn't saved as a query record. [Groq free rate limits](https://console.groq.com/docs/rate-limits)
