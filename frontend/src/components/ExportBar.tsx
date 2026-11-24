import type { JobUrls } from "../api/types";

export function ExportBar({ urls }: { urls: JobUrls }) {
  return (
    <div className="export-bar">
      <a className="btn btn-primary" href={urls.pdf}>
        Baixar partitura (PDF)
      </a>
      <button className="btn btn-outline btn-sm" type="button" onClick={() => window.print()}>
        Imprimir
      </button>
      <a className="btn btn-outline btn-sm" href={urls.svg_download}>
        SVG
      </a>
      <a className="btn btn-outline btn-sm" href={urls.midi}>
        MIDI
      </a>
      <a className="btn btn-outline btn-sm" href={urls.musicxml}>
        MusicXML
      </a>
    </div>
  );
}
