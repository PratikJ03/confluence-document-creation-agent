# Confluence Document Creation Agent

A Streamlit app that drafts technical documentation from your source notes, publishes approved pages to **Confluence**, and creates **Jira** issues. In the default LangChain mode, each write pauses for human approval before it runs through Atlassian MCP.

---

## Using the app

1. **Document Specification.** Enter a title and source notes, choose a target length, and select **Generate & Preview Document**. The Confluence destination comes from the app configuration.
2. **Review & Preview.** Use **Regenerate from scratch** to create a fresh draft or **Suggest changes** to revise it. **Quality & sources** shows citations, source passages, and word count. **Download** offers Markdown, plain text, and an MD5 checksum. When ready, select **Review Confluence action**, check the title and destination, then choose **Approve and send** or **Reject**. The page link appears in the same tab after publication.
3. **Create Jira Task.** Enter the project key, title, and issue details, then select **Review Jira action**. Check the summary, project, issue type, priority, and labels before approving. The issue link appears after creation.

The sidebar shows the Atlassian connection status and model information under **System details**.

## Architecture

The app validates the request, splits the supplied notes into numbered passages in memory, and sends them to the configured model. It checks draft length and citations. Regeneration and revision reuse the same passages. Review the draft before publishing.

LangChain requests the write using a short reference to the saved payload. Its human-in-the-loop workflow pauses before calling the MCP tool. The review screen shows the destination and key details, with the Confluence body or Jira description available in an expandable preview. Approval sends the exact saved payload through LangChain’s MCP adapter. Rejection discards the pending write.

Streamlit renders Mermaid diagrams in the draft preview. For Confluence publishing, supported flowcharts become tables that preserve connections and decision labels, and supported sequence diagrams become ordered message tables with participant notes. Unsupported Mermaid syntax is preserved as source with a notice.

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
- `AGENT_ENGINE=langchain` is the default. Set `AGENT_ENGINE=legacy` to use the direct publishing flow.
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

