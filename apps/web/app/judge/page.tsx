import "../exam.css";
import { Suspense } from "react";
import { JudgeConsole } from "../../components/exam/JudgeConsole";

async function JudgeRouteInner({
  searchParams,
}: {
  searchParams: Promise<{ id?: string }>;
}) {
  const params = await searchParams;
  return <JudgeConsole initialExamId={params.id} />;
}

export default function JudgePage({
  searchParams,
}: {
  searchParams: Promise<{ id?: string }>;
}) {
  return (
    <Suspense fallback={<main className="exam-loading-screen">Loading judge console...</main>}>
      <JudgeRouteInner searchParams={searchParams} />
    </Suspense>
  );
}
