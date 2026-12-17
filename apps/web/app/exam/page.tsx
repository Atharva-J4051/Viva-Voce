import "../exam.css";
import { Suspense } from "react";
import { ExamRoom } from "../../components/exam/ExamRoom";
import { ExamStartScreen } from "../../components/exam/ExamStartScreen";

async function ExamRouteInner({
  searchParams,
}: {
  searchParams: Promise<{ id?: string; demo?: string; split?: string }>;
}) {
  const params = await searchParams;
  if (!params.id && params.demo !== "1") {
    return <ExamStartScreen />;
  }
  return <ExamRoom examId={params.id} autoDemo={params.demo === "1"} initialSplit={params.split === "1"} />;
}

export default function ExamPage({
  searchParams,
}: {
  searchParams: Promise<{ id?: string; demo?: string; split?: string }>;
}) {
  return (
    <Suspense fallback={<main className="exam-loading-screen">Loading exam...</main>}>
      <ExamRouteInner searchParams={searchParams} />
    </Suspense>
  );
}
