import { type MouseEvent, useEffect, useRef } from "react";

interface SheetViewProps {
  svgMarkup: string;
  activeMeasure: number | null;
  onSelectMeasure: (measure: number) => void;
}

/**
 * Partitura renderizada pelo backend (SVG PAS). Cada compasso é um `.measure-group`
 * com `data-measure`; o clique seleciona o compasso e aplica a classe `active`.
 */
export function SheetView({ svgMarkup, activeMeasure, onSelectMeasure }: SheetViewProps) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    container
      .querySelectorAll(".measure-group.active")
      .forEach((element) => element.classList.remove("active"));
    if (activeMeasure === null) return;
    container
      .querySelector(`.measure-group[data-measure="${activeMeasure}"]`)
      ?.classList.add("active");
  }, [activeMeasure, svgMarkup]);

  function handleClick(event: MouseEvent<HTMLDivElement>) {
    const target = event.target as Element;
    const group = target.closest(".measure-group");
    const measure = Number(group?.getAttribute("data-measure"));
    if (group && Number.isInteger(measure) && measure > 0) onSelectMeasure(measure);
  }

  return (
    <div
      ref={containerRef}
      className="sheet-paper"
      onClick={handleClick}
      dangerouslySetInnerHTML={{ __html: svgMarkup }}
    />
  );
}
