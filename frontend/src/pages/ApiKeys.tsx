import { ApiKeysCard, EnvKeyCard } from "../components/ApiKeysCard";
import { PageHeader } from "../components/ui";

export function ApiKeysPage() {
  return (
    <>
      <PageHeader title="API keys" subtitle="Keys for Anthropic, email sign-in and TikTok" />
      <EnvKeyCard />
      <ApiKeysCard />
    </>
  );
}
