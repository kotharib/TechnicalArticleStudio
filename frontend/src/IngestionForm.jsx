import React, { useState } from "react";
import axios from "axios";

const domains = [
  "AI / Agents",
  "Azure Cloud",
  "Python",
  "Workflow Tools",
  "SQL & Data",
  "Architecture",
  "C#",
  "System Design"
];

const ACCEPTED_TYPES = ".pdf,.docx,.txt,.md,.xlsx,.xls,.csv";

function IngestionForm({ onIngest }) {
  const [source, setSource] = useState("");
  const [domain, setDomain] = useState(domains[0]);
  const [content, setContent] = useState("");
  const [referenceLink, setReferenceLink] = useState("");
  const [files, setFiles] = useState([]);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState(null);
  const [activeTab, setActiveTab] = useState("text");
  const [uploadProgress, setUploadProgress] = useState(0);

  const handleFilesChange = (e) => {
    const selectedFiles = Array.from(e.target.files);
    setFiles(selectedFiles);
    if (selectedFiles.length > 0 && !source) {
      setSource(selectedFiles[0].name.replace(/\.[^/.]+$/, ""));
    }
  };

  const handleTextSubmit = async (e) => {
    e.preventDefault();
    setLoading(true);
    setMessage(null);

    try {
      const response = await axios.post("http://localhost:8000/ingest", {
        source,
        domain,
        content,
      });
      setMessage({ type: 'success', text: `Document ingested: ${response.data.source} (${response.data.domain})` });
      setSource("");
      setContent("");
      setReferenceLink("");
      if (onIngest) onIngest();
    } catch (err) {
      const detail = err.response?.data?.detail ?? err.response?.data ?? err.message;
      setMessage({ type: 'error', text: `Error: ${detail}` });
    } finally {
      setLoading(false);
    }
  };

  const handleFileSubmit = async (e) => {
    e.preventDefault();
    if (files.length === 0) {
      setMessage({ type: 'error', text: "Please select at least one file" });
      return;
    }

    setLoading(true);
    setMessage(null);
    setUploadProgress(0);

    try {
      const formData = new FormData();
      files.forEach((file) => {
        formData.append("files", file);
      });
      formData.append("source", source);
      formData.append("domain", domain);
      if (referenceLink) formData.append("reference_link", referenceLink);

      const response = await axios.post("http://localhost:8000/ingest/file", formData, {
        headers: { "Content-Type": "multipart/form-data" },
        onUploadProgress: (progressEvent) => {
          if (progressEvent.total) {
            const percent = Math.round((progressEvent.loaded * 100) / progressEvent.total);
            setUploadProgress(percent);
          }
        },
      });
      setMessage({ type: 'success', text: `Files ingested: ${response.data.total_files} file(s) processed` });
      setFiles([]);
      setSource("");
      setReferenceLink("");
      setUploadProgress(0);
      if (onIngest) onIngest();
    } catch (err) {
      const detail = err.response?.data?.detail ?? err.response?.data ?? err.message;
      setMessage({ type: 'error', text: `Error: ${detail}` });
    } finally {
      setLoading(false);
      setUploadProgress(0);
    }
  };

  return (
    <div className="ingestion-form">
      <h2>Ingest Document</h2>
      <div className="tab-buttons">
        <button
          className={activeTab === "text" ? "active" : ""}
          onClick={() => setActiveTab("text")}
        >
          Text Input
        </button>
        <button
          className={activeTab === "file" ? "active" : ""}
          onClick={() => setActiveTab("file")}
        >
          File Upload
        </button>
      </div>

      {activeTab === "text" && (
        <form onSubmit={handleTextSubmit}>
          <label>
            Source
            <input
              type="text"
              value={source}
              onChange={(e) => setSource(e.target.value)}
              placeholder="e.g., Official Docs, Blog Post"
              required
            />
          </label>

          <label>
            Domain
            <select value={domain} onChange={(e) => setDomain(e.target.value)}>
              {domains.map((option) => (
                <option key={option} value={option}>{option}</option>
              ))}
            </select>
          </label>

          <label>
            Reference Link (optional)
            <input
              type="url"
              value={referenceLink}
              onChange={(e) => setReferenceLink(e.target.value)}
              placeholder="https://example.com/source"
            />
          </label>

          <label>
            Content
            <textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="Paste the document content here..."
              rows={10}
              required
            />
          </label>

          <button type="submit" disabled={loading || !source || !content}>
            {loading ? "Ingesting…" : "Ingest Document"}
          </button>
        </form>
      )}

      {activeTab === "file" && (
        <form onSubmit={handleFileSubmit}>
          <label>
            Source
            <input
              type="text"
              value={source}
              onChange={(e) => setSource(e.target.value)}
              placeholder="e.g., Official Docs, Blog Post (auto-filled from filename)"
              required
            />
          </label>

          <label>
            Domain
            <select value={domain} onChange={(e) => setDomain(e.target.value)}>
              {domains.map((option) => (
                <option key={option} value={option}>{option}</option>
              ))}
            </select>
          </label>

          <label>
            Reference Link (optional)
            <input
              type="url"
              value={referenceLink}
              onChange={(e) => setReferenceLink(e.target.value)}
              placeholder="https://example.com/source"
            />
          </label>

          <label className="file-upload-label">
            Select Files
            <input
              type="file"
              accept={ACCEPTED_TYPES}
              onChange={handleFilesChange}
              multiple
              required
              style={{ display: "none" }}
            />
            <span className="file-upload-text">
              {files.length > 0
                ? `${files.length} file(s) selected`
                : "Click to browse (PDF, DOCX, TXT, MD, XLSX, CSV) — multiple files supported"}
            </span>
          </label>

          {files.length > 0 && (
            <div className="file-list">
              {files.map((file, index) => (
                <div key={index} className="file-list-item">
                  <span className="file-name">{file.name}</span>
                  <span className="file-size">({(file.size / 1024).toFixed(1)} KB)</span>
                </div>
              ))}
            </div>
          )}

          {uploadProgress > 0 && uploadProgress < 100 && (
            <div className="upload-progress">
              <div className="progress-bar">
                <div className="progress-fill" style={{ width: `${uploadProgress}%` }} />
              </div>
              <span className="progress-text">{uploadProgress}%</span>
            </div>
          )}

          <button type="submit" disabled={loading || files.length === 0}>
            {loading ? "Uploading…" : `Ingest ${files.length} File${files.length !== 1 ? "s" : ""}`}
          </button>
        </form>
      )}

      {message && <div className={`message ${message.type}`}>{message.text}</div>}
    </div>
  );
}

export default IngestionForm;