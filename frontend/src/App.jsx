import React, { useState, useEffect } from "react";
import axios from "axios";
import "./App.css";
import IngestionForm from "./IngestionForm";
import KnowledgeBase from "./KnowledgeBase";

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

const platforms = ["LinkedIn", "Medium", "Company Blog", "Dev Community"];

const audiences = ["Beginners", "Developers & Architects", "C-Suite / Executives"];
const styles = ["Deep Dive Guide", "Case Study", "Quick Tutorial", "Thought Leadership"];

function App() {
  // Allow overriding API base via environment variable for flexibility
  const API_BASE = process.env.REACT_APP_API_BASE || "http://localhost:8000";

  const [activeTab, setActiveTab] = useState("generate");
  const [refreshTrigger, setRefreshTrigger] = useState(0);
  const [description, setDescription] = useState("");
  const [domain, setDomain] = useState(domains[0]);
  const [mode, setMode] = useState("Professional");
  const [platform, setPlatform] = useState(platforms[0]);
  const [audience, setAudience] = useState(audiences[1]);
  const [style, setStyle] = useState(styles[0]);
  const [includeCodeExamples, setIncludeCodeExamples] = useState(true);
  const [article, setArticle] = useState("");
  const [images, setImages] = useState([]);
  const [linkedInSummary, setLinkedInSummary] = useState("");
  const [hashtags, setHashtags] = useState("");
  const [ethicsReport, setEthicsReport] = useState(null);
  const [evaluationReport, setEvaluationReport] = useState(null);
  const [wordCount, setWordCount] = useState(0);
  const [readTime, setReadTime] = useState(0);
  const [linkedinPosting, setLinkedinPosting] = useState(false);
  const [linkedinPostStatus, setLinkedinPostStatus] = useState("");
  const [linkedinIntegrationStatus, setLinkedinIntegrationStatus] = useState("checking");
  const [linkedinAuthorized, setLinkedinAuthorized] = useState(false);
  const [linkedinAuthUrl, setLinkedinAuthUrl] = useState("");
  const [showLinkedInModal, setShowLinkedInModal] = useState(false);
  const [loading, setLoading] = useState(false);
  const [toast, setToast] = useState({ show: false, message: "", type: "error" });
  const [appClosed, setAppClosed] = useState(false);

  // Trigger Mermaid diagram rendering whenever article content changes
  useEffect(() => {
    if (article && window.mermaid) {
      try {
        window.mermaid.contentLoaded();
      } catch (err) {
        console.error("Mermaid rendering error:", err);
      }
    }
  }, [article]);

  // Calculate word count and read time
  useEffect(() => {
    if (article) {
      const cleanText = article.replace(/<\/?[^>]+(>|$)/g, "");
      const words = cleanText.trim().split(/\s+/).filter(w => w.length > 0).length;
      setWordCount(words);
      setReadTime(Math.max(1, Math.ceil(words / 200)));
    } else {
      setWordCount(0);
      setReadTime(0);
    }
  }, [article]);

  useEffect(() => {
    const fetchLinkedInStatus = async () => {
      try {
        const response = await axios.get(`${API_BASE}/linkedin/status`);
        const status = response.data;
        setLinkedinAuthorized(Boolean(status.authorized));
        setLinkedinAuthUrl(status.auth_url || "");

        if (status.authorized) {
          setLinkedinIntegrationStatus("connected");
        } else if (status.configured) {
          setLinkedinIntegrationStatus("authorization_required");
        } else {
          setLinkedinIntegrationStatus("disconnected");
        }
      } catch (err) {
        setLinkedinIntegrationStatus("error");
      }
    };
    fetchLinkedInStatus();
  }, [API_BASE]);

  const safeString = (value) => {
    if (value === null || value === undefined) return "";
    if (typeof value === "string") return value;
    return JSON.stringify(value, null, 2);
  };

  const showToast = (message, type = "error") => {
    setToast({ show: true, message, type });
    setTimeout(() => setToast({ show: false, message: "", type }), 5000);
  };

  const copyToClipboard = async () => {
    if (!article) return;
    try {
      await navigator.clipboard.writeText(article);
      showToast("Article HTML copied to clipboard!", "success");
    } catch (err) {
      showToast("Failed to copy HTML code.", "error");
    }
  };

  const generateArticle = async () => {
    if (!description.trim()) {
      showToast("Please enter a description for the article", "error");
      return;
    }

    setLoading(true);
    setEthicsReport(null);
    setEvaluationReport(null);

    try {
      const response = await axios.post(`${API_BASE}/generate`, {
        description,
        domain,
        mode,
        platform,
        include_code_examples: includeCodeExamples,
        audience,
        style,
      });

      setArticle(safeString(response.data.article));
      setImages(response.data.images || []);
      setLinkedInSummary(safeString(response.data.linkedin_summary));
      setHashtags(safeString(response.data.hashtags));
      setEthicsReport(response.data.ethics_report);
      setEvaluationReport(response.data.evaluation_report);
      setLinkedinPostStatus("");
      showToast("Article generated successfully!", "success");
    } catch (err) {
      const detail = err.response?.data?.detail ?? err.response?.data ?? err.message;
      showToast(safeString(detail), "error");
    } finally {
      setLoading(false);
    }
  };

  const openLinkedInModal = () => {
    if (!linkedInSummary.trim()) {
      showToast("A LinkedIn summary is required before publishing.", "error");
      return;
    }
    setShowLinkedInModal(true);
  };

  const authorizeLinkedIn = async () => {
    if (!linkedinAuthUrl) {
      showToast("LinkedIn authorization is not configured properly.", "error");
      return;
    }
    window.location.href = linkedinAuthUrl;
  };

  const closeLinkedInModal = () => {
    setShowLinkedInModal(false);
  };

  const postToLinkedInConfirmed = async () => {
    if (!linkedInSummary.trim()) {
      showToast("A LinkedIn summary is required before posting.", "error");
      return;
    }

    setLinkedinPosting(true);
    setLinkedinPostStatus("");

    try {
      const response = await axios.post(`${API_BASE}/linkedin/post`, {
        summary: linkedInSummary,
        hashtags,
        title: description,
        article,
      });

      setLinkedinPostStatus("LinkedIn post created successfully.");
      showToast("LinkedIn post published successfully!", "success");
      setShowLinkedInModal(false);
      return response.data;
    } catch (err) {
      const detail = err.response?.data?.detail ?? err.response?.data ?? err.message;
      setLinkedinPostStatus(`Failed to post to LinkedIn: ${safeString(detail)}`);
      showToast(safeString(detail), "error");
    } finally {
      setLinkedinPosting(false);
    }
  };

  const saveDraft = () => {
    const blob = new Blob([article], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `article_draft_${new Date().toISOString().slice(0,10)}.txt`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const exportAsHTML = () => {
    if (!article) return;
    const fullHtml = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>${description || "Technical Article"}</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; line-height: 1.7; max-width: 900px; margin: 40px auto; padding: 0 20px; color: #1f2937; }
    h1 { font-size: 2.2rem; color: #111827; }
    h2 { font-size: 1.6rem; border-bottom: 2px solid #e5e7eb; padding-bottom: 8px; color: #1e40af; }
    h3 { font-size: 1.25rem; color: #1f2937; }
    pre { background: #1e293b; color: #f8fafc; padding: 16px; border-radius: 8px; overflow-x: auto; }
    code { font-family: monospace; }
    .callout { padding: 16px; border-radius: 8px; margin: 20px 0; }
    .callout.executive { background: #f0f9ff; border-left: 4px solid #0284c7; }
    .callout.tip { background: #ecfdf5; border-left: 4px solid #10b981; }
    .callout.warning { background: #fffbe6; border-left: 4px solid #f59e0b; }
    .callout.info { background: #f3f4f6; border-left: 4px solid #6b7280; }
  </style>
</head>
<body>
${article}
</body>
</html>`;
    const blob = new Blob([fullHtml], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${(description || "article").toLowerCase().replace(/[^a-z0-9]+/g, "_")}.html`;
    anchor.click();
    URL.revokeObjectURL(url);
    showToast("Article exported as HTML!", "success");
  };

  const exportAsMarkdown = () => {
    if (!article) return;
    let md = article
      .replace(/<div class="callout executive"><h3>(.*?)<\/h3><p>(.*?)<\/p><\/div>/gi, "> **$1**\n> $2\n\n")
      .replace(/<div class="callout tip"><strong>(.*?)<\/strong>(.*?)<\/div>/gi, "> 💡 **$1** $2\n\n")
      .replace(/<div class="callout warning"><strong>(.*?)<\/strong>(.*?)<\/div>/gi, "> ⚠️ **$1** $2\n\n")
      .replace(/<div class="callout info"><strong>(.*?)<\/strong>(.*?)<\/div>/gi, "> ℹ️ **$1** $2\n\n")
      .replace(/<h1>(.*?)<\/h1>/gi, "# $1\n\n")
      .replace(/<h2>(.*?)<\/h2>/gi, "## $1\n\n")
      .replace(/<h3>(.*?)<\/h3>/gi, "### $1\n\n")
      .replace(/<pre><code class="language-(.*?)">([\s\S]*?)<\/code><\/pre>/gi, "```$1\n$2\n```\n\n")
      .replace(/<pre><code>([\s\S]*?)<\/code><\/pre>/gi, "```\n$1\n```\n\n")
      .replace(/<p>(.*?)<\/p>/gi, "$1\n\n")
      .replace(/<li>(.*?)<\/li>/gi, "- $1\n")
      .replace(/<[^>]+>/g, "");
    
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${(description || "article").toLowerCase().replace(/[^a-z0-9]+/g, "_")}.md`;
    anchor.click();
    URL.revokeObjectURL(url);
    showToast("Article exported as Markdown!", "success");
  };

  const closeApp = () => {
    try {
      window.close();
    } catch (err) {
      console.error("Close app failed:", err);
    }
    setAppClosed(true);
    showToast(
      "Close action initiated. If the browser blocked it, use the browser window controls or refresh.",
      "success"
    );
  };

  const regenerate = () => {
    generateArticle();
  };

  const handleIngest = () => {
    setRefreshTrigger(prev => prev + 1);
  };

  return (
    <div className="app-container">
      {showLinkedInModal && (
        <div className="linkedin-modal-overlay">
          <div className="linkedin-modal">
            <h2>Publish to LinkedIn</h2>
            <p className="modal-description">
              Confirm the content that will be posted to LinkedIn. You can still edit the LinkedIn summary in the main panel if needed.
            </p>
            <div className="linkedin-modal-content">
              <h3>LinkedIn Summary Preview</h3>
              <pre>{linkedInSummary || "No summary available."}</pre>
            </div>
            <div className="linkedin-modal-content">
              <h3>Hashtags</h3>
              <pre>{hashtags || "#LinkedIn #TechnicalWriting"}</pre>
            </div>
            <div className="linkedin-modal-actions">
              <button className="linkedin-modal-confirm" onClick={postToLinkedInConfirmed} disabled={linkedinPosting}>
                {linkedinPosting ? "Posting…" : "Confirm Publish"}
              </button>
              <button className="linkedin-modal-close" onClick={closeLinkedInModal} disabled={linkedinPosting}>
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
      <header className="header">
        <div className="header-content">
          <div className="header-title">
            <h1>AI Article Generator</h1>
            <p>Senior Technical Writer + Architect</p>
          </div>
          <div className="header-actions">
            <nav className="tab-bar">
              <button
                className={activeTab === "generate" ? "active" : ""}
                onClick={() => setActiveTab("generate")}
              >
                Generate Article
              </button>
              <button
                className={activeTab === "knowledge" ? "active" : ""}
                onClick={() => setActiveTab("knowledge")}
              >
                Knowledge Base
              </button>
            </nav>
            <div className={`linkedin-status linkedin-${linkedinIntegrationStatus}`}>
              {linkedinIntegrationStatus === "checking" && "LinkedIn: Checking..."}
              {linkedinIntegrationStatus === "connected" && "LinkedIn: Connected"}
              {linkedinIntegrationStatus === "authorization_required" && "LinkedIn: Authorization required"}
              {linkedinIntegrationStatus === "disconnected" && "LinkedIn: Not configured"}
              {linkedinIntegrationStatus === "error" && "LinkedIn: Status error"}
            </div>
            <button className="close-app-button" onClick={closeApp}>
              ✕ Close App
            </button>
          </div>
        </div>
      </header>

      <main className="main-content">
        <div className="content-area">
          {activeTab === "generate" && (
            <div className="generate-content">
              <aside className="sidebar">
                <h1>Article Configuration</h1>
                <p>Customize your article generation</p>

                <label>
                  Description
                  <input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Enter a detailed description" />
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
                  Writing Mode
                  <select value={mode} onChange={(e) => setMode(e.target.value)}>
                    <option value="Professional">Professional</option>
                    <option value="Creative">Creative</option>
                  </select>
                </label>

                <label>
                  Target Platform
                  <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
                    {platforms.map((option) => (
                      <option key={option} value={option}>{option}</option>
                    ))}
                  </select>
                </label>

                <label>
                  Target Audience
                  <select value={audience} onChange={(e) => setAudience(e.target.value)}>
                    {audiences.map((option) => (
                      <option key={option} value={option}>{option}</option>
                    ))}
                  </select>
                </label>

                <label>
                  Article Style
                  <select value={style} onChange={(e) => setStyle(e.target.value)}>
                    {styles.map((option) => (
                      <option key={option} value={option}>{option}</option>
                    ))}
                  </select>
                </label>

                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={includeCodeExamples}
                    onChange={(e) => setIncludeCodeExamples(e.target.checked)}
                  />
                  Include code examples
                </label>

                <button onClick={generateArticle} disabled={loading || !description} className="generate-button">
                  {loading ? "Generating…" : "Generate Article"}
                </button>
                <div className="sidebar-action-row">
                  <button onClick={regenerate} disabled={loading || !article} className="secondary-btn">
                    Regenerate
                  </button>
                  <button onClick={saveDraft} disabled={!article} className="secondary-btn">
                    Save Draft
                  </button>
                </div>

                <div className="status-panel">
                  <h2>Content Audit</h2>
                  
                  {!ethicsReport && !evaluationReport && (
                    <div className="status-awaiting">Awaiting article generation...</div>
                  )}

                  {ethicsReport && (
                    <div className={`ethics-card ${ethicsReport.passed ? 'passed' : 'failed'}`}>
                      <h3>Ethics & Safety Audit</h3>
                      <div className="ethics-badge">
                        {ethicsReport.passed ? "✅ Passed" : "❌ Review Needed"}
                      </div>
                      <p className="ethics-summary">{ethicsReport.summary}</p>
                      {ethicsReport.details && Object.entries(ethicsReport.details).length > 0 && (
                        <details className="ethics-details">
                          <summary>Audit Details</summary>
                          <ul>
                            {Object.entries(ethicsReport.details).map(([key, val]) => (
                              <li key={key}>
                                <strong>{key.replace('_', ' ').replace(/\b\w/g, c => c.toUpperCase())}:</strong> {val}
                              </li>
                            ))}
                          </ul>
                        </details>
                      )}
                    </div>
                  )}

                  {evaluationReport && (
                    <div className="evaluation-card">
                      <h3>Expert Panel Evaluation</h3>
                      
                      <div className="evaluation-metric">
                        <div className="metric-header">
                          <span>Technical Accuracy</span>
                          <span className="score">{evaluationReport.technical_accuracy}/5</span>
                        </div>
                        <div className="progress-bar-container">
                          <div className="progress-bar" style={{ width: `${evaluationReport.technical_accuracy * 20}%` }}></div>
                        </div>
                      </div>

                      <div className="evaluation-metric">
                        <div className="metric-header">
                          <span>Clarity & Structure</span>
                          <span className="score">{evaluationReport.clarity_structure}/5</span>
                        </div>
                        <div className="progress-bar-container">
                          <div className="progress-bar" style={{ width: `${evaluationReport.clarity_structure * 20}%` }}></div>
                        </div>
                      </div>

                      <div className="evaluation-metric">
                        <div className="metric-header">
                          <span>Creative Effectiveness</span>
                          <span className="score">{evaluationReport.creative_effectiveness}/5</span>
                        </div>
                        <div className="progress-bar-container">
                          <div className="progress-bar" style={{ width: `${evaluationReport.creative_effectiveness * 20}%` }}></div>
                        </div>
                      </div>

                      <div className="evaluation-metric">
                        <div className="metric-header">
                          <span>Professional Tone</span>
                          <span className="score">{evaluationReport.professional_tone}/5</span>
                        </div>
                        <div className="progress-bar-container">
                          <div className="progress-bar" style={{ width: `${evaluationReport.professional_tone * 20}%` }}></div>
                        </div>
                      </div>

                      <div className="evaluation-metric">
                        <div className="metric-header">
                          <span>Ethical Compliance</span>
                          <span className="score">{evaluationReport.ethical_compliance}/5</span>
                        </div>
                        <div className="progress-bar-container">
                          <div className="progress-bar" style={{ width: `${evaluationReport.ethical_compliance * 20}%` }}></div>
                        </div>
                      </div>

                      {evaluationReport.revision_needed && (
                        <div className="revision-needed-box">
                          <h4>⚠️ Revision Recommended</h4>
                          <p>{evaluationReport.revision_instructions}</p>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </aside>

              <div className="editor-panel">
                <section className="preview-card">
                  <div className="preview-card-header">
                    <h2>Article Preview</h2>
                    {article && (
                      <div className="preview-card-actions">
                        <div className="article-meta-info">
                          <span>{wordCount} words</span>
                          <span className="separator">•</span>
                          <span>{readTime} min read</span>
                        </div>
                        <button className="copy-html-btn" onClick={exportAsMarkdown} title="Export as Markdown file">
                          📝 .MD
                        </button>
                        <button className="copy-html-btn" onClick={exportAsHTML} title="Export as styled HTML page">
                          🌐 .HTML
                        </button>
                        <button className="copy-html-btn" onClick={copyToClipboard} title="Copy compiled HTML content">
                          📋 Copy HTML
                        </button>

                      </div>
                    )}
                  </div>
                  {images.length > 0 && (
                    <div className="image-gallery">
                      <h3>Generated Images</h3>
                      <div className="images-grid">
                        {images.map((image, index) => (
                          <div key={index} className="image-item">
                            {image.url ? (
                              <img src={image.url} alt={image.alt} />
                            ) : (
                              <div className="image-placeholder">
                                <p>Image generation failed</p>
                                <small>{image.description}</small>
                              </div>
                            )}
                            <p className="image-caption">{image.description}</p>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                  <div
                    className="article-content"
                    dangerouslySetInnerHTML={{ __html: article }}
                  />
                  {!article && (
                    <div className="article-placeholder">
                      Generated article with rich formatting and images will appear here...
                    </div>
                  )}
                </section>

                <section className="summary-card">
                  <h3>LinkedIn Summary</h3>
                  <textarea value={linkedInSummary} readOnly />
                  <h3>Hashtags</h3>
                  <textarea value={hashtags} readOnly />
                  {linkedinAuthorized ? (
                    <button
                      className="linkedin-post-button"
                      onClick={openLinkedInModal}
                      disabled={!linkedInSummary || linkedinPosting}
                    >
                      {linkedinPosting ? "Posting to LinkedIn…" : "Publish to LinkedIn"}
                    </button>
                  ) : linkedinAuthUrl ? (
                    <button className="linkedin-post-button" onClick={authorizeLinkedIn}>
                      Authorize LinkedIn
                    </button>
                  ) : (
                    <div className="linkedin-note">
                      LinkedIn is not configured. Please set client ID and secret in backend environment or use the /linkedin/auth-url flow.
                    </div>
                  )}
                  {linkedinPostStatus && (
                    <div className="linkedin-post-status">{linkedinPostStatus}</div>
                  )}
                  {linkedinAuthorized && (
                    <p className="linkedin-note">
                      Use this button to publish the generated LinkedIn summary directly to your connected LinkedIn account.
                    </p>
                  )}
                </section>
              </div>
            </div>

          )}

          {activeTab === "knowledge" && (
            <div className="knowledge-content">
              <div className="knowledge-panel">
                <IngestionForm onIngest={handleIngest} />
                <KnowledgeBase refreshTrigger={refreshTrigger} onRefresh={handleIngest} />
              </div>
            </div>
          )}
        </div>
      </main>

      {appClosed ? (
        <div className="app-closed-overlay">
          <div className="app-closed-card">
            <h2>Application Closed</h2>
            <p>
              The close action was triggered. If the browser blocked auto-close, use the
              browser window controls or refresh to reopen.
            </p>
            <button className="reopen-app-button" onClick={() => setAppClosed(false)}>
              Reopen App
            </button>
          </div>
        </div>
      ) : (
        toast.show && (
          <div className={`toast-notification toast-${toast.type}`}>
            <div className="toast-content">
              <span className="toast-message">{toast.message}</span>
              <button
                className="toast-close"
                onClick={() => setToast({ show: false, message: "", type: "" })}
              >
                ✕
              </button>
            </div>
          </div>
        )
      )}
    </div>
  );
}

export default App;
