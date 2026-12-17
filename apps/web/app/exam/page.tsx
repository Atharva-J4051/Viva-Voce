import "../exam.css";
import { Suspense } from "react";
import { ExamRoom } from "../../components/exam/ExamRoom";

async function ExamRouteInner({
  searchParams,
}: {
  searchParams: Promise<{ id?: string; demo?: string }>;
}) {
  const params = await searchParams;
  return <ExamRoom examId={params.id} autoDemo={params.demo === "1"} />;
}

export default function ExamPage({
  searchParams,
}: {
  searchParams: Promise<{ id?: string; demo?: string }>;
}) {
  return (
    <Suspense fallback={<main className="exam-loading-screen">Loading exam...</main>}>
      <ExamRouteInner searchParams={searchParams} />
    </Suspense>
  );
}
