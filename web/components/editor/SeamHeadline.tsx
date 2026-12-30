import { EMOJI_EM, lineParts, SEAM_BOX, seamBox } from "./seam";

const EMOJI_ZOOM = 1.2; // datorns emoji är mindre än Notos, som servern ritar

/** split: rubriken i en vit ruta mitt på skarven, överst av allt. Raderna och måtten som servern. H: bildens höjd på skärmen.
 * Rutan ritas i px av 1080x1920 och skalas ner, så att webbläsaren inte avrundar raderna. */
export function SeamHeadline({ text, H }: { text: string; H: number }) {
  const box = seamBox(text);
  if (!box) return null;
  return (
    <div
      data-testid="seam-headline"
      className="pointer-events-none absolute top-1/2 left-1/2 bg-white text-center whitespace-nowrap text-black"
      style={{
        width: box.width,
        height: box.height,
        transform: `translate(-50%, -50%) scale(${H / 1920})`,
        paddingTop: SEAM_BOX.padY,
        borderRadius: SEAM_BOX.radius,
        fontFamily: "Poppins",
        fontKerning: "none", // servern ritar utan
        fontSize: box.size,
        lineHeight: `${box.line}px`,
      }}
    >
      {box.lines.map((line, i) => (
        <div key={i} style={{ height: box.line }}>
          {lineParts(line).map((part, j) =>
            j % 2 ? (
              <span key={j} className="relative top-[0.07em] inline-block text-center leading-[0]" style={{ width: `${EMOJI_EM / EMOJI_ZOOM}em`, fontSize: `${EMOJI_ZOOM}em` }}>
                {part}
              </span>
            ) : (
              part
            )
          )}
        </div>
      ))}
    </div>
  );
}
