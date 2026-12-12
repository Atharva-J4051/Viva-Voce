import { ERROR_COPY, type ErrorKind } from "@/lib/errors";

export default function ErrorNotice({ kind, detail, id }: { kind: ErrorKind; detail?: string; id?: string }) {
  return (
    <div className="error" role="alert" id={id}>
      <strong>{ERROR_COPY[kind].title}</strong>
      <span>{detail || ERROR_COPY[kind].help}</span>
    </div>
  );
}
