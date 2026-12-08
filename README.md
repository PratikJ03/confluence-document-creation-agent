# Confluence Document Creation Agent

An enterprise AI agent that generates grounded, high-quality technical documentation from user-supplied source materials and publishes them directly to **Atlassian Confluence** using the **Model Context Protocol (MCP)**, **Amazon OpenSearch**, and **Amazon Bedrock**.

---

## Using the app

1. **Document Specification.** Enter a title and source notes, choose a target length, and select **Generate & Preview Document**. The Confluence destination comes from the app configuration.
2. **Review & Preview.** Read the draft, use **Regenerate from scratch** for a fresh draft from the original sources, or use **Suggest changes** to revise the current draft with feedback. Expand **Quality & sources** for word count, citations, warnings, and retrieved passages. **Download** contains Markdown, plain text, and a checksum. After you select **Confirm & Publish to Confluence**, the result and page link appear in the same tab.
3. **Create Jira Task.** Fill in the issue details and submit the form to create a Jira issue through Atlassian MCP.

The sidebar shows the Atlassian connection status. Model and OpenSearch information are under **System details**.

## Architecture and content safety

The app validates and screens the request, retrieves relevant passages using OpenSearch or its local fallback, and sends the grounded prompt to the configured model. It screens the generated draft before showing it and checks its length and citations. Regeneration and revision reuse the original retrieved passages.

Content screening uses a separate request to the configured model. It covers the title, source notes, revision feedback, generated drafts, and the approved document before publication. If screening blocks the text or cannot verify it, the app stops the action and shows a warning. A blocked revision leaves the previous draft available. Model-based screening can miss inappropriate content, so review the draft before publishing.

In LangChain mode, LangChain runs document generation and requests the designated Atlassian tool after the user initiates a write. The app checks that the model requested the expected tool exactly once and that all arguments match the approved values before sending the MCP call. Confluence publication requires explicit confirmation. After publication, the app shows the page link and indexes the document.

---

## 🚀 Getting Started

### 1. Prerequisites & Virtual Environment
From your powershell terminal:
```powershell
cd "I:\AI agent\Document_Creation_agent"
# You can use the existing virtual environment or create one:
..\book-ai-agent\venv\Scripts\pip install -r requirements.txt
```

### 2. Environment Variables
Copy `.env.example` to `.env` and configure your credentials:
```powershell
cp .env.example .env
```
Key settings:
- `LLM_PROVIDER=bedrock` (default)
- `BEDROCK_MODEL_ID` selects the Bedrock model. See `.env.example` for a sample value.
- `AGENT_ENGINE=langchain` enables LangChain generation and tool calling. The default is `legacy`.
- `ATLASSIAN_MCP_URL=https://mcp.atlassian.com/v2/mcp`
- `OPENSEARCH_ENDPOINT=` (optional; falls back to in-memory store if blank)

### 3. Running with Docker (Recommended)

Build and launch the container with Docker Compose:
```powershell
cd "I:\AI agent\Document_Creation_agent"
docker compose up --build -d
```
Access the application at: **`http://localhost:8501`**

To stop the container:
```powershell
docker compose down
```

### 4. Running Locally (Without Docker)
```powershell
cd "I:\AI agent\Document_Creation_agent"
..\book-ai-agent\venv\Scripts\streamlit run app.py
```

### 5. Running the Automated Tests
```powershell
cd "I:\AI agent\Document_Creation_agent"
..\book-ai-agent\venv\Scripts\pytest tests
```

