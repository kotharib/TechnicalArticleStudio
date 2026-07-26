import React from "react";

function DeleteConfirmationModal({ isOpen, title, message, confirmLabel, cancelLabel, onConfirm, onCancel, loading = false }) {
  if (!isOpen) return null;

  return (
    <div className="modal-overlay" onClick={onCancel}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-icon">
          <svg width="48" height="48" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg">
            <circle cx="24" cy="24" r="22" stroke="#dc2626" strokeWidth="2" fill="#fef2f2" />
            <path d="M24 16v8M24 30h.01" stroke="#dc2626" strokeWidth="2.5" strokeLinecap="round" />
          </svg>
        </div>
        <h3 className="modal-title">{title}</h3>
        <p className="modal-message">{message}</p>
        <div className="modal-actions">
          <button className="modal-cancel-btn" onClick={onCancel} disabled={loading}>
            {cancelLabel || "Cancel"}
          </button>
          <button className="modal-confirm-btn" onClick={onConfirm} disabled={loading}>
            {loading ? "Deleting…" : confirmLabel || "Delete"}
          </button>
        </div>
      </div>
    </div>
  );
}

export default DeleteConfirmationModal;