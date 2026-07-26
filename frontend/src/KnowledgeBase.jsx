import React, { useState, useEffect } from "react";
import axios from "axios";
import DeleteConfirmationModal from "./DeleteConfirmationModal";

function KnowledgeBase({ refreshTrigger, onRefresh }) {
  const [documents, setDocuments] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [selectedIds, setSelectedIds] = useState(new Set());
  const [deleteLoading, setDeleteLoading] = useState(false);
  const [deleteModal, setDeleteModal] = useState({
    show: false,
    type: "single",
    docId: null,
    docSource: "",
    count: 0,
  });

  const fetchDocuments = async () => {
    setLoading(true);
    setError("");
    try {
      const response = await axios.get("http://localhost:8000/documents");
      setDocuments(response.data.documents);
      setSelectedIds(new Set());
    } catch (err) {
      const detail = err.response?.data?.detail ?? err.response?.data ?? err.message;
      setError(detail);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchDocuments();
  }, [refreshTrigger]);

  const toggleSelect = (id) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (selectedIds.size === documents.length) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(documents.map((doc) => doc.id)));
    }
  };

  const openDeleteModal = (id, source) => {
    setDeleteModal({ show: true, type: "single", docId: id, docSource: source, count: 1 });
  };

  const openBulkDeleteModal = () => {
    setDeleteModal({
      show: true,
      type: "bulk",
      docId: null,
      docSource: "",
      count: selectedIds.size,
    });
  };

  const closeDeleteModal = () => {
    setDeleteModal((prev) => ({ ...prev, show: false }));
  };

  const handleDeleteConfirm = async () => {
    setDeleteLoading(true);
    try {
      if (deleteModal.type === "single") {
        await axios.delete(`http://localhost:8000/documents/${deleteModal.docId}`);
        setDocuments((prev) => prev.filter((doc) => doc.id !== deleteModal.docId));
        setSelectedIds((prev) => {
          const next = new Set(prev);
          next.delete(deleteModal.docId);
          return next;
        });
      } else {
        const ids = Array.from(selectedIds).join(",");
        await axios.delete(`http://localhost:8000/documents?ids=${ids}`);
        setDocuments((prev) => prev.filter((doc) => !selectedIds.has(doc.id)));
        setSelectedIds(new Set());
      }
      closeDeleteModal();
    } catch (err) {
      const detail = err.response?.data?.detail ?? err.message;
      setError(`Delete failed: ${detail}`);
      closeDeleteModal();
    } finally {
      setDeleteLoading(false);
    }
  };

  return (
    <div className="knowledge-base">
      <h2>Knowledge Base</h2>
      <div className="kb-header">
        <button onClick={fetchDocuments} disabled={loading} className="refresh-button">
          {loading ? "Loading…" : "Refresh"}
        </button>
        {selectedIds.size > 0 && (
          <button
            className="delete-button bulk-delete"
            onClick={openBulkDeleteModal}
            disabled={deleteLoading}
          >
            Delete Selected ({selectedIds.size})
          </button>
        )}
      </div>
      {error && <div className="message error">{error}</div>}
      <div className="documents-list">
        {documents.length === 0 ? (
          <p>No documents ingested yet.</p>
        ) : (
          documents.map((doc) => (
            <div key={doc.id} className="document-card">
              <div className="document-card-header">
                <label className="document-select">
                  <input
                    type="checkbox"
                    checked={selectedIds.has(doc.id)}
                    onChange={() => toggleSelect(doc.id)}
                  />
                  <span className="checkbox-custom"></span>
                </label>
                <h3>{doc.source}</h3>
                <button
                  className="delete-button single-delete"
                  onClick={() => openDeleteModal(doc.id, doc.source)}
                  disabled={deleteLoading}
                  title="Delete document"
                >
                  ✕
                </button>
              </div>
              <p><strong>Domain:</strong> {doc.domain}</p>
              <p><strong>Created:</strong> {new Date(doc.created_at).toLocaleString()}</p>
              {doc.reference_link && (
                <p>
                  <strong>Reference:</strong>{" "}
                  <a href={doc.reference_link} target="_blank" rel="noopener noreferrer">
                    {doc.reference_link}
                  </a>
                </p>
              )}
              <details>
                <summary>Content Preview</summary>
                <pre>{doc.content.substring(0, 500)}...</pre>
              </details>
            </div>
          ))
        )}
      </div>

      <DeleteConfirmationModal
        isOpen={deleteModal.show}
        title={
          deleteModal.type === "single"
            ? "Delete Document"
            : "Delete Documents"
        }
        message={
          deleteModal.type === "single"
            ? `Are you sure you want to delete "${deleteModal.docSource}"? This action cannot be undone.`
            : `Are you sure you want to delete ${deleteModal.count} selected document(s)? This action cannot be undone.`
        }
        confirmLabel="Delete"
        cancelLabel="Cancel"
        onConfirm={handleDeleteConfirm}
        onCancel={closeDeleteModal}
        loading={deleteLoading}
      />
    </div>
  );
}

export default KnowledgeBase;