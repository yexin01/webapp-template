import { ReferenceTag, referenceTags } from "@/features/api-reference";

/** One page per tag of the document, all made when the app is built: any other address is a 404. */
export const dynamicParams = false;

export function generateStaticParams() {
  return referenceTags().map(({ slug }) => ({ tag: slug }));
}

type Props = { params: Promise<{ tag: string }> };

export async function generateMetadata({ params }: Props) {
  const { tag } = await params;
  const name = referenceTags().find(({ slug }) => slug === tag)?.name;
  return { title: name ? `API reference: ${name}` : "API reference" };
}

export default async function ApiReferenceTagPage({ params }: Props) {
  return <ReferenceTag slug={(await params).tag} />;
}
