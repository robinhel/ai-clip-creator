import { SEAM_BOX, seamBox } from "./seam";

/** split: rubriken i en vit ruta mitt på skarven, överst av allt. Raderna och måtten som servern. H: bildens höjd på skärmen. */
export function SeamHeadline({ text, H }: { text: string; H: number }) {
  const box = seamBox(text);
  if (!box) return null;
  const px = H / 1920;
  return (
    <div
      data-testid="seam-headline"
      className="pointer-events-none absolute top-1/2 left-1/2 -translate-1/2 bg-white text-center whitespace-nowrap text-black"
      style={{
        width: box.width * px,
        padding: `${SEAM_BOX.padY * px}px 0`,
        borderRadius: SEAM_BOX.radius * px,
        fontFamily: "Poppins",
        fontKerning: "none", // servern ritar utan
        fontSize: box.size * px,
        lineHeight: `${box.line * px}px`,
      }}
    >
      {box.lines.map((line, i) => (
        <div key={i} style={{ height: box.line * px }}>
          {line}
        </div>
      ))}
    </div>
  );
}
