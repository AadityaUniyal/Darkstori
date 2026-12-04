import { useState, useRef } from 'react';
import { motion } from 'framer-motion';
import { useQueryClient } from '@tanstack/react-query';
import { UploadCloud, Download, CheckCircle2, AlertTriangle, X, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { api } from '../services/api';
import { Button } from './ui/page';

const SAMPLE_TEMPLATES = {
  inventory: {
    filename: "darkstor_inventory_template.csv",
    headers: "store_id,batch_code,product_name,category,quantity,base_price,current_price,expiry_time,freshness_score\n",
    // Headers only: a download must not invite accidental imports of demo
    // inventory into a real tenant.
    rows: ''
  },
};

/**
 * SHA-256 of the file text, hex. Sent as the Idempotency-Key so uploading the
 * same file twice writes nothing the second time.
 */
export async function fileKey(text) {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) return null;
  const digest = await subtle.digest('SHA-256', new globalThis.TextEncoder().encode(text));
  return `csv-${Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('')}`;
}

export default function UniversalDataImporter({ isOpen, onClose, onSuccess }) {
  const queryClient = useQueryClient();
  const [fileText, setFileText] = useState('');
  const [importType] = useState('inventory');
  const [isDragging, setIsDragging] = useState(false);
  const [parsedRows, setParsedRows] = useState([]);
  const [validationErrors, setValidationErrors] = useState([]);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const fileInputRef = useRef(null);

  if (!isOpen) return null;

  const handleDownloadTemplate = () => {
    const template = SAMPLE_TEMPLATES[importType];
    const blob = new Blob([template.headers + template.rows], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.setAttribute('download', template.filename);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    toast.success(`Downloaded ${template.filename}`);
  };

  const parseCSV = (text) => {
    const lines = text.trim().split(/\r?\n/).filter(line => line.trim().length > 0);
    if (lines.length < 2) {
      toast.error("CSV file contains no data rows.");
      return;
    }
    const headers = lines[0].split(',').map(h => h.trim().toLowerCase());
    const rows = [];
    const errors = [];

    for (let i = 1; i < lines.length; i++) {
      const parts = lines[i].split(',').map(p => p.trim());
      if (parts.length !== headers.length) {
        errors.push(`Row ${i}: Expected ${headers.length} columns, found ${parts.length}`);
        continue;
      }
      const row = {};
      headers.forEach((h, idx) => {
        row[h] = parts[idx];
      });

      // Validations
      const qty = parseInt(row.quantity, 10);
      const price = parseFloat(row.base_price);
      const storeId = parseInt(row.store_id, 10);
      if (!Number.isInteger(storeId) || storeId <= 0) errors.push(`Row ${i}: A valid store_id is required`);
      if (!row.batch_code) errors.push(`Row ${i}: batch_code is required for safe re-imports`);
      if (!row.expiry_time || Number.isNaN(Date.parse(row.expiry_time))) errors.push(`Row ${i}: A valid expiry_time is required`);
      if (isNaN(qty) || qty < 0) errors.push(`Row ${i}: Invalid quantity "${row.quantity}"`);
      if (isNaN(price) || price <= 0) errors.push(`Row ${i}: Invalid price "${row.base_price}"`);
      if (!row.product_name) errors.push(`Row ${i}: Missing product name`);

      rows.push(row);
    }

    setValidationErrors(errors);
    setParsedRows(rows);
  };

  const handleFileUpload = (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!file.name.endsWith('.csv')) {
      toast.error("Please upload a .csv file");
      return;
    }
    const reader = new FileReader();
    reader.onload = (event) => {
      setFileText(event.target.result);
      parseCSV(event.target.result);
    };
    reader.readAsText(file);
  };

  const handleCommitImport = async () => {
    if (parsedRows.length === 0) return;
    if (validationErrors.length > 0) {
      toast.error(`Please fix ${validationErrors.length} validation errors before importing.`);
      return;
    }

    setIsSubmitting(true);
    try {
      const payload = parsedRows.map(r => ({
        source: 'manual_csv_upload',
        batch_code: r.batch_code,
        store_id: parseInt(r.store_id, 10),
        product_name: r.product_name,
        category: r.category || 'General',
        quantity: parseInt(r.quantity, 10),
        base_price: parseFloat(r.base_price),
        current_price: parseFloat(r.current_price || r.base_price),
        expiry_time: r.expiry_time,
        // A missing freshness reading stays missing: the queue blocks markdowns
        // on unmeasured batches rather than assuming they are perfectly fresh.
        freshness_score: Number.isNaN(parseFloat(r.freshness_score)) ? null : parseFloat(r.freshness_score),
        decay_rate_per_hour: 0.02
      }));

      const idempotencyKey = await fileKey(fileText);
      const result = await api.syncInventoryBatchesBulk(payload, { idempotencyKey });
      if (result?.replayed) {
        toast.info('This file was already imported. Nothing was changed.');
      } else {
        toast.success(`Imported ${payload.length} inventory batch${payload.length === 1 ? '' : 'es'}.`);
      }
      queryClient.invalidateQueries({ queryKey: ['stock'] });
      queryClient.invalidateQueries({ queryKey: ['decision-queue'] });

      if (onSuccess) onSuccess();
      onClose();
    } catch (err) {
      const detail = err?.response?.data?.detail;
      toast.error(typeof detail === 'string' ? detail : 'Import failed. Check the file, your connection and your role.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const ready = parsedRows.length > 0 && validationErrors.length === 0;

  return (
    <div className="fixed inset-0 z-[1000] flex items-center justify-center bg-foreground/40 p-4" onClick={onClose}>
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-labelledby="importer-title"
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.22, ease: [0.2, 0.9, 0.1, 1] }}
        className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden border border-foreground bg-background text-foreground shadow-label"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-foreground px-5 py-4">
          <div>
            <p className="eyebrow">Import · batch inventory</p>
            <h3 id="importer-title" className="mt-1 font-sign text-3xl font-extrabold uppercase leading-none">Load batches from CSV</h3>
            <p className="mt-1.5 text-xs text-muted-foreground">Stock batches with expiry dates from your WMS or POS. batch_code identifies each batch so a file can be re-imported safely.</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close importer"
            className="grid h-8 w-8 shrink-0 place-items-center text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
          >
            <X size={16} />
          </button>
        </div>

        <div className="space-y-5 overflow-y-auto p-5">
          <div className="flex items-center justify-between gap-4 border border-foreground/15 bg-card px-4 py-3">
            <div>
              <p className="text-[13px] font-semibold">Need the column layout?</p>
              <p className="mt-0.5 font-mono text-[10.5px] leading-relaxed text-muted-foreground">
                {SAMPLE_TEMPLATES[importType].headers.trim().split(',').join(' · ')}
              </p>
            </div>
            <Button variant="secondary" size="sm" onClick={handleDownloadTemplate} className="shrink-0">
              <Download size={13} /> Template
            </Button>
          </div>

          <div
            role="button"
            tabIndex={0}
            onClick={() => fileInputRef.current?.click()}
            onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInputRef.current?.click(); } }}
            onDragOver={(e) => { e.preventDefault(); setIsDragging(true); }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              const file = e.dataTransfer.files?.[0];
              if (file) handleFileUpload({ target: { files: [file] } });
            }}
            className={`cursor-pointer border-2 border-dashed px-6 py-9 text-center transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
              isDragging ? 'border-foreground bg-sticker-400/20' : 'border-foreground/30 hover:border-foreground'
            }`}
          >
            <input ref={fileInputRef} type="file" accept=".csv" onChange={handleFileUpload} className="hidden" />
            <UploadCloud size={28} strokeWidth={1.5} className="mx-auto mb-2 text-foreground" />
            <p className="text-sm font-semibold">Click or drop a CSV file</p>
            <p className="mt-1 text-xs text-muted-foreground">Exports from Unicommerce, Vinculum or Excel work if the columns match.</p>
          </div>

          {validationErrors.length > 0 && (
            <div role="alert" className="border border-coral-500 bg-coral-500/10 px-4 py-3 text-xs text-coral-700 dark:text-coral-300">
              <p className="flex items-center gap-1.5 font-semibold">
                <AlertTriangle size={14} /> {validationErrors.length} problem{validationErrors.length === 1 ? '' : 's'} in this file
              </p>
              <ul className="mt-1.5 space-y-0.5 font-mono text-[11px]">
                {validationErrors.slice(0, 3).map((err, idx) => <li key={idx}>{err}</li>)}
                {validationErrors.length > 3 && <li>…and {validationErrors.length - 3} more</li>}
              </ul>
            </div>
          )}

          {ready && (
            <div>
              <div className="mb-2 flex items-center justify-between">
                <p className="eyebrow">Preview · {parsedRows.length} valid record{parsedRows.length === 1 ? '' : 's'}</p>
                <span className="flex items-center gap-1 font-mono text-[11px] uppercase tracking-[0.08em] text-fresh"><CheckCircle2 size={13} /> Checked</span>
              </div>
              <div className="max-h-48 overflow-y-auto border border-foreground/15">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 border-b border-foreground bg-background font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
                    <tr>
                      <th className="px-3 py-2 font-medium">Product</th>
                      <th className="px-3 py-2 font-medium">Category</th>
                      <th className="px-3 py-2 text-right font-medium">Qty</th>
                      <th className="px-3 py-2 text-right font-medium">Base price</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-foreground/10">
                    {parsedRows.slice(0, 5).map((row, idx) => (
                      <tr key={idx}>
                        <td className="px-3 py-2 font-medium">{row.product_name}</td>
                        <td className="px-3 py-2 text-muted-foreground">{row.category}</td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums">{row.quantity}</td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums">₹{row.base_price}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-foreground/15 px-5 py-3.5">
          <Button variant="ghost" size="sm" onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            size="sm"
            onClick={handleCommitImport}
            disabled={!ready || isSubmitting}
          >
            {isSubmitting ? (
              <><Loader2 size={14} className="animate-spin" /> Importing…</>
            ) : (
              <>Import {parsedRows.length} record{parsedRows.length === 1 ? '' : 's'}</>
            )}
          </Button>
        </div>
      </motion.div>
    </div>
  );
}
