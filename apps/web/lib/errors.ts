export type ErrorKind =
  | "invalid_url" | "repo_unavailable" | "timeout" | "unsupported"
  | "server" | "network" | "malformed";

export const ERROR_COPY: Record<ErrorKind, { title: string; help: string }> = {
  invalid_url: {
    title: "That is not a GitHub repository link",
    help: "Use the form https://github.com/owner/repository.",
  },
  repo_unavailable: {
    title: "We could not open that repository",
    help: "It may be private, renamed or deleted. Check that it opens in a private browser window.",
  },
  timeout: {
    title: "That took too long",
    help: "Try again, or use a smaller repository.",
  },
  unsupported: {
    title: "No supported code found",
    help: "This MVP inspects Python (.py) repositories. Try a repository with supported Python files.",
  },
  server: {
    title: "The server ran into a problem",
    help: "Your typed text is still here. Wait a moment and try again.",
  },
  network: {
    title: "We could not reach the server",
    help: "Check your connection and that the backend is running, then try again.",
  },
  malformed: {
    title: "The server sent a reply we could not read",
    help: "Try again. If it repeats, the backend and frontend formats do not match.",
  },
};

export class ApiError extends Error {
  constructor(
    public kind: ErrorKind,
    public detail?: string,
    public code?: string,
  ) {
    super(detail || ERROR_COPY[kind].title);
    this.name = "ApiError";
  }
}
