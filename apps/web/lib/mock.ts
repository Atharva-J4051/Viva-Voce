// MOCK MODE: every value here is sample data. Nothing reads a real repository.
import { ApiError } from "./errors";
import type { Api, Evidence, Question, Turn } from "./types";

const createUser: Evidence = {
  evidence_id: "ev1", file_path: "app/main.py", symbol: "create_user", start_line: 12, end_line: 22,
  snippet: `@app.post("/users", status_code=201)
def create_user(payload: UserIn, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    existing = db.query(User).filter(User.email == email).first()
    if existing:
        raise HTTPException(409, "Email already registered")

    user = User(email=email, password=hash_password(payload.password))
    db.add(user)
    db.commit()
    return {"id": user.id, "email": user.email}`,
};

const hashPassword: Evidence = {
  evidence_id: "ev2", file_path: "app/security.py", symbol: "hash_password", start_line: 5, end_line: 8,
  snippet: `def hash_password(password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    digest = bcrypt.hashpw(password.encode(), salt)
    return digest.decode()`,
};

const getDb: Evidence = {
  evidence_id: "ev3", file_path: "app/db.py", symbol: "get_db", start_line: 9, end_line: 14,
  snippet: `def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()`,
};

const QUESTIONS: Question[] = [
  { question_id: "q1", tier: "CODE_WALKTHROUGH", evidence: [createUser],
    question: "Walk me through what happens when a request reaches create_user." },
  { question_id: "q2", tier: "DESIGN_RATIONALE", evidence: [hashPassword],
    question: "What does the salt do in hash_password, and what would change if you lowered the rounds?" },
  { question_id: "q3", tier: "EDGE_CASE", evidence: [getDb],
    question: "An exception is raised while a request is using this database session. What happens next?" },
];

const FOLLOW_UP: Question = {
  question_id: "q1f", tier: "EDGE_CASE",
  question: "Two requests with the same email arrive at the same moment. Can both pass the check?",
  evidence: [{ ...createUser, start_line: 15, end_line: 17,
    snippet: `    existing = db.query(User).filter(User.email == email).first()
    if existing:
        raise HTTPException(409, "Email already registered")` }],
};

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function createMockApi(delayMs = 900): Api {
  let turns: Turn[] = [];
  let index = 0;

  return {
    async analyze(url) {
      await wait(delayMs * 2);
      // Put one of these words in the repository name to preview an error screen.
      if (url.includes("private")) throw new ApiError("repo_unavailable");
      if (url.includes("slow")) throw new ApiError("timeout");
      if (url.includes("broken")) throw new ApiError("server");
      const unsupported = url.includes("unsupported");
      return {
        session_id: "mock-session",
        repo_name: "sample-project",
        languages: unsupported ? ["cobol"] : ["python"],
        files: unsupported ? [] : [createUser, hashPassword, getDb].map((e) => ({
          path: e.file_path, language: "python",
          functions: [{ name: e.symbol, start_line: e.start_line, end_line: e.end_line }],
        })),
        hotspots: unsupported ? [] : [
          { ...createUser, reason: "API route with validation and a database write" },
          { ...hashPassword, reason: "Password handling" },
          { ...getDb, reason: "Database session setup and cleanup" },
        ].map(({ file_path, symbol, start_line, end_line, reason }) => ({ file_path, symbol, start_line, end_line, reason })),
      };
    },
    async start() {
      await wait(delayMs);
      turns = [];
      index = 0;
      return QUESTIONS[0];
    },
    async answer(_session, questionId, answer) {
      await wait(delayMs);
      const asked = questionId === FOLLOW_UP.question_id ? FOLLOW_UP : QUESTIONS[index];
      turns.push({ turn_id: `t${turns.length + 1}`, question: asked.question, answer,
        is_follow_up: asked === FOLLOW_UP });
      // Sample rule only: a short first answer triggers the follow-up.
      if (questionId === "q1" && answer.trim().split(/\s+/).length < 25) {
        return { assessment: { status: "partial", short_feedback: "Sample feedback: one case is worth a closer look." },
          follow_up: FOLLOW_UP };
      }
      index += 1;
      return { assessment: { status: "strong", short_feedback: "Sample feedback: answer recorded." },
        next_question: QUESTIONS[index] ?? null };
    },
    async report() {
      await wait(delayMs);
      const dims: [string, number, string][] = [
        ["conceptual_clarity", 3, "Sample reason: the main ideas were explained clearly."],
        ["architectural_reasoning", 2, "Sample reason: a design choice was named without its trade-off."],
        ["code_comprehension", 3, "Sample reason: the request flow was traced in order."],
        ["edge_case_awareness", 1, "Sample reason: concurrent requests were not fully covered."],
      ];
      return {
        rubric: dims.map(([dimension, score, reason]) => ({ dimension, score, reason })),
        transcript: turns,
        evidence: [createUser, hashPassword, getDb],
        limitations: [
          "These scores are sample data and are not based on your answers.",
          "A viva report cannot prove who wrote the code.",
        ],
        human_review_note: "Automated feedback is assistive and should be reviewed by a human.",
      };
    },
  };
}
