/* Print plain-text receipts through a hidden iframe (thermal printers take the browser's print dialog). */

export async function printText(text: string): Promise<void> {
  const f = document.createElement("iframe");
  f.style.position = "fixed";
  f.style.width = "0";
  f.style.height = "0";
  f.style.border = "0";
  document.body.appendChild(f);
  const doc = f.contentDocument!;
  doc.open();
  doc.write(
    `<!doctype html><html><head><meta charset="utf-8"><style>@page{margin:4mm}body{margin:0}pre{font:12px/1.35 ui-monospace,Menlo,monospace;white-space:pre}</style></head><body><pre></pre></body></html>`,
  );
  doc.close();
  doc.querySelector("pre")!.textContent = text;
  f.contentWindow!.focus();
  f.contentWindow!.print();
  setTimeout(() => f.remove(), 2000);
}

