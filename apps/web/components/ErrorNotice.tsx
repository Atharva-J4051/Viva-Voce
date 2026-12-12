import { ERROR_COPY, type ErrorKind } from "@/lib/errors";

export default function ErrorNotice({ kind, id }: { kind: ErrorKind; id?: string }) {
  return (
    <div className="error" role="alert" id={id}>
      <strong>{ERROR_COPY[kind].title}</strong>
      <span>{ERROR_COPY[kind].help}</span>
    </div>
  );
}
