/** Tout ce que l'administrateur règle pour les autres. Chaque carte lit et corrige ses propres erreurs : une panne de l'une ne cache pas les autres. */
import { LoaderCircle, ShieldAlert, ShieldCheck } from "lucide-react";
import { day } from "../api";
import { Accounts } from "../components/Accounts";
import { ActivityCard } from "../components/Activity";
import { BaseCard, PriceCard } from "../components/Credits";
import { Queue } from "../components/Queue";
import { DiskCard } from "../disk";
import { cx } from "../components/ui";
import { useStore } from "../store";

export function Administration({ username }: { username: string }) {
  const failed = !!useStore().certificate?.error; // à traiter : sa carte passe devant
  return <main className="account admin-page">
    <header><h1 tabIndex={-1}>Administration</h1></header>
    {failed && <CertificateCard />}
    <Accounts admin={username} />
    <div className="account-columns"><div><BaseCard />{!failed && <CertificateCard />}<DiskCard /></div><PriceCard /></div>
    <div className="card"><Queue owners /></div>
    <ActivityCard />
  </main>;
}

function CertificateCard() {
  const { certificate } = useStore(); // null : le direct ne l'a pas encore donné
  return <section className="card" aria-labelledby="certificate-title"><h2 id="certificate-title">Certificat HTTPS</h2>
    {!certificate ? <LoaderCircle size={18} className="spin" role="status" aria-label="Chargement du certificat" />
      : <div className={cx("certificate", certificate.error && "failed")}>
        {certificate.error ? <ShieldAlert size={18} aria-hidden /> : <ShieldCheck size={18} aria-hidden />}
        <div><b>{certificate.error ? "À vérifier" : certificate.expires ? `Valable jusqu'au ${day(certificate.expires)}` : "Aucun certificat"}</b>
          <p className="muted">{certificate.error ?? "Il se renouvelle tout seul, avant sa fin."}</p></div>
      </div>}</section>;
}
