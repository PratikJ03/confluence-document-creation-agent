# Confluence Document Creation Agent

An AI agent that drafts technical documentation from supplied source notes and publishes approved pages to **Atlassian Confluence** via the **Model Context Protocol (MCP)**.

---

## Using the app

1. **Document Specification.** Enter a title and source notes, choose a target length, and select **Generate & Preview Document**. The Confluence destination comes from the app configuration.
2. **Review & Preview.** Read the draft, use **Regenerate from scratch** for a fresh draft from the original sources, or use **Suggest changes** to revise the current draft with feedback. Expand **Quality & sources** for word count, citations, warnings, and retrieved passages. **Download** contains Markdown, plain text, and a checksum. After you select **Confirm & Publish to Confluence**, the result and page link appear in the same tab.
3. **Create Jira Task.** Fill in the issue details and submit the form to create a Jira issue through Atlassian MCP.

The sidebar shows the Atlassian connection status and model information under **System details**.

## Architecture

The app validates the request, splits the supplied notes into numbered passages in memory, and sends them to the configured model. It checks draft length and citations. Regeneration and revision reuse the same passages. Review the draft before publishing.

In LangChain mode, LangChain runs document generation and requests the designated Atlassian tool after the user initiates a write. The app checks that the model requested the expected tool exactly once and that all arguments match the approved values before sending the MCP call. Confluence publication requires explicit confirmation. After publication, the app shows the page link.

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
- `AGENT_ENGINE=langchain` is the default. Select **Review Confluence action** or **Review Jira action**, check the pending action, and select **Approve and send** or **Reject**. Set `AGENT_ENGINE=legacy` to use the direct publishing flow.
- `ATLASSIAN_MCP_URL=https://mcp.atlassian.com/v2/mcp`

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

