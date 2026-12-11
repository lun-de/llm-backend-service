import { Construction } from "lucide-react";

export function PlaceholderPage({ title, description }: { title: string; description: string }) {
  return <section className="placeholder panel"><Construction size={34} /><h1>{title}</h1><p>{description}</p><span>该模块将在后续 FE 阶段接入现有后端 API。</span></section>;
}
