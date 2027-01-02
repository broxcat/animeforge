"""Commande `animeforge`. Les films passent par la même file que le site ; `demo` reste entièrement simulée."""

import argparse
import getpass
import sqlite3
import sys
import time
import warnings
from contextlib import closing

from animeforge import films, owned, reserve, terminal, voicecli
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.fake import Scenario, fake_engines
from animeforge.engines.real import real_engines
from animeforge.films import Refused
from animeforge.gpu import GpuBusy
from animeforge.pipeline import SHOT_STEPS, Pipeline, PipelineError
from animeforge.storyboard import Storyboard, split_shot

NOT_READY = 78  # EX_CONFIG : systemd ne relance pas en boucle


def demo_score(job) -> float:
    """Refuse la première vidéo du deuxième plan, pour montrer le contrôle qualité."""
    return 0.4 if (job.step, job.shot, job.take) == ("qc-video", "p2", 1) else 0.9


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="animeforge", description="Studio d'animation anime local.")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="produire un film factice de 3 plans")
    demo.add_argument("--idea", default="Retrouvailles sur les toits")
    write = commands.add_parser("write", help="écrire un storyboard depuis une idée, sans rien rendre")
    write.add_argument("idea")
    write.add_argument("--simulate", action="store_true", help="modèle simulé, sans GPU")
    read = commands.add_parser("read", help="afficher un storyboard : résumés et répliques en français, fiches en anglais")
    read.add_argument("project")
    shorten = commands.add_parser("shorten", help="remplacer une réplique trop longue")
    shorten.add_argument("project")
    shorten.add_argument("shot")
    shorten.add_argument("number", type=int, help="numéro de la réplique dans le plan, à partir de 1")
    shorten.add_argument("text")
    split = commands.add_parser("split", help="mettre la deuxième réplique d'un plan dans un nouveau plan")
    split.add_argument("project")
    split.add_argument("shot")
    resume = commands.add_parser("resume", help="reprendre un film : ce qui manque, en respectant les accords")
    resume.add_argument("project")
    resume.add_argument("--auto", action="store_true", help="sans arrêt : aucun accord demandé jusqu'au film")
    resume.add_argument("--simulate", action="store_true", help="modèles simulés, service arrêté")
    redo = commands.add_parser("redo", help="refaire un seul plan")
    redo.add_argument("project")
    redo.add_argument("shot")
    redo.add_argument("--from", dest="first", choices=SHOT_STEPS[:3], default="image")
    redo.add_argument("--auto", action="store_true", help="sans arrêt : la première image réussie est retenue")
    redo.add_argument("--simulate", action="store_true", help="modèles simulés, service arrêté")
    status = commands.add_parser("status", help="lister les projets, ou les prises d'un projet")
    status.add_argument("project", nargs="?")
    serve = commands.add_parser("serve", help="lancer l'interface web en HTTPS sur le réseau local")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--https-port", type=int, default=Settings.https_port)
    serve.add_argument("--http-port", type=int, default=Settings.http_port, help="ne fait que rediriger vers HTTPS")
    serve.add_argument("--simulate", action="store_true", help="tous les modèles simulés, sans GPU")
    serve.add_argument("--simulate-seconds", type=float, default=2, help="durée de chaque calcul simulé")
    account = commands.add_parser("account", help="le compte administrateur de l'interface web")
    actions = account.add_subparsers(dest="action", required=True)
    for name, text in (("create", "créer le compte"), ("password", "changer le mot de passe (demande l'ancien)"),
                       ("reset", "nouveau mot de passe sans l'ancien, et fin des attentes"),
                       ("rename", "changer l'identifiant"), ("show", "dire si le compte existe")):
        actions.add_parser(name, help=text)
    adopted = actions.add_parser("adopt", help="créations sans compte : les lister, ou les rendre à l'administrateur")
    adopted.add_argument("uid", nargs="?")
    cert = commands.add_parser("cert", help="l'autorité et le certificat du HTTPS")
    actions = cert.add_subparsers(dest="action", required=True)
    for name, text in (("create", "créer l'autorité si besoin, puis le certificat du serveur"),
                       ("show", "fichier à copier, empreinte et dates"), ("renew", "refaire le certificat du serveur")):
        actions.add_parser(name, help=text)
    cleanup = commands.add_parser("cleanup", help="la suppression automatique des anciennes créations")
    actions = cleanup.add_subparsers(dest="action", required=True)
    shown = actions.add_parser("preview", help="ce qui serait supprimé ; ne change rien")
    shown.add_argument("--days", type=int, choices=(7, 30, 90), help="durée à essayer, sinon celle du réglage")
    commands.add_parser("disk", help="le remplissage de la réserve disque de l'hôte (code 0, 1 : avertissement, 2 : plein)")
    voicecli.add_parser(commands)
    commands.add_parser("password", help="remplacée par « account »")
    return parser


def show_status(db: Database, ident: str | None, space: owned.Space | None = None):
    if ident is None:
        for project in db.projects():
            if space is None or space.owns(db, project["id"]):
                print(project["id"], project["idea"])
        return
    if db.project(ident) is None or (space and not space.owns(db, ident)):
        raise PipelineError(f"projet inconnu : {ident}")
    for t in db.takes(ident, active_only=False):
        score = "" if t["score"] is None else f" note {t['score']:.2f}"
        if t["cause"]:
            score += f" cause {t['cause']}"
        old = "" if t["active"] else " (remplacée)"
        print(f"{t['path']} graine {t['seed']} {t['model']} {t['seconds']:.2f} s{score}{old}")
    for f in db.failures(ident):
        print(f"ÉCHEC {f['shot'] or 'scène'}, étape {f['step']} : {f['error']}")


def show_storyboard(board: Storyboard):
    print(board.title)
    if board.music:
        print("Musique :", board.music)
    for c in board.characters:
        print(f"\nPersonnage {c.id} : {c.name}. {c.role}".rstrip())
        print(f"  Voix : {c.voice}\n  Fiche : {c.description}")
    for p in board.places:
        print(f"\nDécor {p.id} : {p.description}")
    for o in board.objects:
        unused = "" if any(o.id in s.objects for s in board.shots) else " (cité dans aucun plan)"
        print(f"\nObjet {o.id} : {o.description}{unused}")
    names = {c.id: c.name for c in board.characters}
    for s in board.shots:
        print(f"\nPlan {s.id}, {s.framing}, {s.duration:g} s" + (f", décor {s.place}" if s.place else "")
              + (f", objets : {', '.join(s.objects)}" if s.objects else ""))
        print(f"  {s.summary or s.action}")
        for number, line in enumerate(s.lines, 1):
            print(f"  Réplique {number}, {names[line.character]} : « {line.text} »")
        if s.sounds:
            print("  Bruitages :", ", ".join(s.sounds))


def terminal_space(settings: Settings) -> owned.Space:
    """Le terminal crée pour l'administrateur et ne lit que ses projets. Prépare la base au passage."""
    from animeforge.accounts import Accounts

    uid = owned.migrate(settings, Accounts(settings.config_dir))
    return owned.Space(uid, renders=True, admin=True)


def known_project(db: Database, space: owned.Space, ident: str):
    if not space.owns(db, ident):
        raise PipelineError(f"projet inconnu : {ident}")


def write_storyboard(pipeline: Pipeline, space: owned.Space, idea: str):
    """Modèle simulé, sans file ni GPU."""
    started = time.monotonic()
    try:
        ident, board = pipeline.write(idea)
    finally:
        print(f"{len(pipeline.drafts)} essai(s) refusé(s), {time.monotonic() - started:.0f} s.")
    with pipeline.db.transaction():
        space.claim(pipeline.db, ident)
        films.register(pipeline.db, ident, idea.strip())
    show_storyboard(board)
    print(f"\nModèle simulé : la scène ne dépend pas de ton idée. Storyboard enregistré : projet {ident}.")


def write_film(settings: Settings, space: owned.Space, idea: str) -> int:
    """Le film est mis dans la file ; on attend son storyboard, puis il attend l'accord."""
    idea = Pipeline._idea(idea)
    started = time.monotonic()
    ident = terminal.write(settings, lambda db: space.create_film(db, idea, "normal", False))
    print(f"Projet {ident}", flush=True)
    film = terminal.follow(settings, real_engines(settings), ident, lambda text: print(text, flush=True))
    with closing(Database(settings.db_path)) as db:
        board = films.board_of(db, ident)
    if board is None:
        print(film["error"] or film["queue_error"] or "Le storyboard n'est pas écrit : la file est en pause.",
              f"Pour réessayer : animeforge resume {ident}", file=sys.stderr)
        return 1
    show_storyboard(board)
    print(f"\n{time.monotonic() - started:.0f} s. Storyboard enregistré : projet {ident}. Il attend ton accord : "
          f"valide dans le site, ou « animeforge resume {ident} --auto ».")
    return 0


def engines_for(settings: Settings, simulate: bool):
    if not simulate:
        return real_engines(settings)
    engines = fake_engines()
    if terminal.service_runs(settings, engines):
        raise Refused("--simulate est impossible quand le service tourne : arrête-le, ou retire l'option.")
    return engines


def resume_project(settings: Settings, pipeline: Pipeline, space: owned.Space, args) -> int:
    ident = args.project
    if not terminal.is_film(settings, ident):
        done = pipeline.db.takes(ident, "film")
        if done:  # ancien rendu simulé, déjà fini : rien à relancer
            print("Film :", settings.projects_dir / ident / done[-1]["path"])
            return 0
        project = pipeline.db.project(ident)
        if project is None:
            raise PipelineError(f"projet inconnu : {ident}")
        with pipeline.db.transaction():
            films.register(pipeline.db, ident, project["idea"])
    return terminal.resume(settings, engines_for(settings, args.simulate), ident, args.auto, space)


def redo_shot(settings: Settings, space: owned.Space, args) -> int:
    if args.first == "voice":
        raise Refused("Les films sont muets : les voix viendront avec AF-11.")
    if not terminal.is_film(settings, args.project):
        raise PipelineError(f"{args.project} n'est pas un film : ses plans ne se refont pas.")
    return terminal.redo(settings, engines_for(settings, args.simulate), args.project, args.shot, args.first,
                         args.auto, space)


def edit_film(settings: Settings, space: owned.Space, args) -> int:
    """shorten et split sur un film : les prises qui en dépendent sont écartées."""
    ident, shot_id = args.project, args.shot
    notes: list[str] = []

    def change(db):
        board = films.board_of(db, ident)
        shot = board and board.shot(shot_id)
        if shot is None:
            raise Refused(f"plan inconnu : {shot_id}.")
        if args.command == "shorten":
            text = args.text.strip()
            if not 1 <= args.number <= len(shot.lines) or not text:
                raise Refused(f"Le plan {shot_id} a {len(shot.lines)} réplique(s), et le nouveau texte ne doit pas "
                              "être vide.")
            lines = [line.model_dump() for line in shot.lines]
            lines[args.number - 1]["text"] = text
            build = films.edit_shot(shot_id, {"lines": lines, "duration": max(2.0, min(shot.duration, 5.0))})
        else:
            if len(shot.lines) != 2:
                raise Refused(f"Le plan {shot_id} n'a pas deux répliques : il n'y a rien à découper.")
            used = {s.id for s in board.shots} | {t["shot"] for t in films.takes_of(db, ident)}
            new_id = next(c for n in range(2, 1000) if (c := f"{shot_id[:36]}-{n}") not in used)
            notes.append(f"Nouveau plan {new_id} après {shot_id}. À relire : leur résumé et leur action, identiques.")

            def build(new):
                index = next(i for i, s in enumerate(new.shots) if s.id == shot_id)
                new.shots[index:index + 1] = split_shot(new.shots[index], new_id)
                return new
        notes.extend(films.correct(db, ident, films.row(db, ident)["revision"], True, build, space))

    terminal.write(settings, change)
    for note in notes:
        print(note)
    print(f"Plan {shot_id} corrigé. Lis : animeforge read {ident}. Puis : animeforge resume {ident}")
    return 0


def ask(prompt: str) -> str:
    """Saisie masquée. Sans terminal, getpass afficherait le mot de passe : on refuse."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt)


def new_password() -> str:
    from animeforge.accounts import MIN_LENGTH, AccountError

    first = ask(f"Nouveau mot de passe ({MIN_LENGTH} caractères au moins) : ")
    if first != ask("Encore une fois : "):
        raise AccountError("Les deux saisies sont différentes.")
    return first


def day(seconds: float) -> str:
    return time.strftime("%d/%m/%Y", time.localtime(seconds))


def adopt(settings: Settings, uid: str | None) -> int:
    """Créations d'un propriétaire sans compte : les lister, ou les rattacher à l'administrateur."""
    from animeforge.accounts import COMMAND, AccountError, Accounts

    accounts = Accounts(settings.config_dir)
    try:
        admin = terminal_space(settings).uid
        if admin is None:
            raise AccountError(f"Aucun compte. Lance d'abord : {COMMAND} account create")
        with closing(Database(settings.db_path)) as db:
            if uid:
                number = owned.adopt(db, uid, admin, accounts.uids())
                print(f"{number} projet(s) et personnage(s) rattaché(s) à l'administrateur, avec leurs images et "
                      "leurs films.")
                return 0
            found = owned.ownerless(db.conn, accounts.uids())
        names = accounts.former_names(found.keys())
        for owner, kept in found.items():
            print(f"{owner}  {names.get(owner, 'nom inconnu')} : {kept['projects']} projet(s), "
                  f"{kept['media']} image(s), {kept['characters']} personnage(s)")
        print(f"Pour les rattacher à l'administrateur : {COMMAND} account adopt UID" if found
              else "Toutes les créations ont un compte.")
        return 0
    except (AccountError, owned.MigrationError) as error:
        print(error, "Rien n'a changé.", file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError) as error:
        print(f"La base ne répond pas ({error}). Rien n'a changé.", file=sys.stderr)
        return 1


def manage_account(settings: Settings, action: str) -> int:
    """Aucun mot de passe en argument, ni affiché, ni gardé en clair."""
    from animeforge.accounts import COMMAND, AccountError, Accounts, TooMany

    accounts = Accounts(settings.config_dir)
    try:
        found = accounts.account()
        if action == "show":
            if found is None:
                print(f"Aucun compte. Crée-le : {COMMAND} account create")
                return 1
            print(f"Compte administrateur « {found['username']} », créé le {day(found['created'])}, "
                  f"mot de passe changé le {day(found['password_changed'])}.")
            return 0
        if action == "create":
            if found is not None:
                raise AccountError(f"Un compte administrateur existe déjà : un seul est permis. "
                                   f"Voir {COMMAND} account --help")
            accounts.create(input("Identifiant : "), new_password())
            print("Compte créé.")
        elif found is None:
            raise AccountError(f"Aucun compte. Lance d'abord : {COMMAND} account create")
        elif action == "rename":
            accounts.rename(input("Nouvel identifiant : "))
            print("Identifiant changé.")
        else:
            if action == "password" and not accounts.matches(ask("Mot de passe actuel : "), found):
                raise AccountError(f"Mot de passe actuel incorrect. Oublié ? {COMMAND} account reset")
            accounts.set_password(new_password())
            print("Mot de passe changé. Toutes les sessions sont fermées.")
    except (AccountError, TooMany) as error:
        print(error, "Rien n'a changé.", file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError) as error:
        return unreadable(accounts.path, error)
    except getpass.GetPassWarning:
        print("Lance cette commande dans un terminal : la saisie ne peut pas être masquée ici.", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nAnnulé. Rien n'a changé.", file=sys.stderr)
        return 1
    return 0


def unreadable(path, error) -> int:
    """Rien n'est effacé d'office. 78 : systemd ne relance pas en boucle. Panne passagère : 1."""
    from animeforge.accounts import COMMAND

    text = str(error)
    if "not a database" in text or "malformed" in text:
        print(f"La base des comptes est abîmée ({path}). Mets-la de côté avec « mv {path} {path}.abimee », "
              f"puis recrée le compte : {COMMAND} account create. Les projets ne sont pas touchés.",
              file=sys.stderr)
        return NOT_READY
    if isinstance(error, (PermissionError, IsADirectoryError)) or "unable to open" in text or "readonly" in text:
        print(f"La base des comptes est illisible ({path}) : {text}. Vérifie qu'elle appartient à forge "
              f"(« ls -l {path} ») et rends-la-lui avec « sudo chown forge:forge {path} ».", file=sys.stderr)
        return NOT_READY
    print(f"La base des comptes ne répond pas ({path}) : {text}. Elle est peut-être occupée, ou le disque "
          "plein : libère de la place au besoin, puis réessaie.", file=sys.stderr)
    return 1


def certificates_of(settings: Settings):
    from animeforge.certs import Certificates

    return Certificates(settings.tls_dir, settings.address, settings.name)


def manage_certificates(settings: Settings, action: str) -> int:
    from animeforge.accounts import COMMAND
    from animeforge.certs import CertError, expiry

    try:
        certificates = certificates_of(settings)
        if action == "create":
            if certificates.create_authority():
                print("Autorité créée.")
            else:
                print("L'autorité existe déjà : elle est gardée.")
            if certificates.due():
                certificates.issue()
        elif action == "renew":
            certificates.issue()
            print("Certificat refait. Le service le prend à son prochain démarrage : "
                  "sudo systemctl restart animeforge-web")
        if not (certificates.ca.is_file() and certificates.server.is_file()):
            print(f"Aucun certificat. Crée-le : {COMMAND} cert create")
            return 1
        print(f"À copier sur les appareils : {certificates.ca}")
        print(f"Empreinte SHA-256 de l'autorité : {certificates.fingerprint()}")
        print(f"Empreinte SHA-1 (celle que Windows affiche) : {certificates.fingerprint('sha1')}")
        print(f"Autorité valable jusqu'au {day(expiry(certificates.ca))}, "
              f"certificat du serveur jusqu'au {day(expiry(certificates.server))}.")
    except (CertError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def show_cleanup(settings: Settings, days: int | None) -> int:
    """La même liste que l'interface, sans rien écrire dans la base."""
    from animeforge import cleanup
    from animeforge.accounts import Accounts

    if not settings.db_path.is_file():
        print(f"Aucune base dans {settings.projects_dir} : rien à supprimer.")
        return 0
    try:
        with closing(cleanup.read_only(settings)) as db:
            state = cleanup.read_state(db)
            days = days or state["days"] or cleanup.DEFAULT_DAYS
            # Base d'avant l'isolement : tout y est à l'administrateur.
            owner = owned.admin_of(Accounts(settings.config_dir)) if owned.marked(db) else cleanup.ALL
            found = cleanup.preview(db, settings, days, time.time(), owner)
    except (sqlite3.Error, OSError) as error:
        print(f"La base des projets ne se lit pas ({error}). Rien n'est supprimé.", file=sys.stderr)
        return 1
    if state["suspended"]:
        print(state["suspended"])
    print("Suppression automatique " + (f"active, après {state['days']} jours."
                                        if state["active"] else "désactivée : rien ne sera supprimé."))
    print(f"\nAvec {days} jours, partiraient, au plus tôt à la date dite : {len(found['delete'])} élément(s), "
          f"{size(found['freed_bytes'])}.")
    for item in found["delete"]:
        print(f"  {day(item['delete_at'])}  {describe(item)}")
    print(f"\nGardés : {len(found['kept'])}.")
    for item in found["kept"]:
        print(f"  {item['reason']} : {describe(item)}")
    print(f"\nTrop récents pour être annoncés : {found['later']['count']}, {size(found['later']['bytes'])}. "
          f"Place utilisée : {size(found['used_bytes'])}.")
    return 0


def size(octets: int) -> str:
    return f"{octets / 1e9:.1f} Go" if octets >= 1e9 else f"{octets / 1e6:.1f} Mo"


def describe(item: dict) -> str:
    kind = "prises du projet" if item["kind"] == "takes" else "création"
    created = day(item["created"]) if item["created"] else "date inconnue"
    return f"{kind} {item['id']} « {item['title']} », du {created}, {size(item['size'])}"


def serve_web(settings: Settings, args) -> int:
    import asyncio
    import logging

    from animeforge import server
    from animeforge.accounts import COMMAND, Accounts, Unmigratable
    from animeforge.api import create_app

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    accounts = Accounts(settings.config_dir)
    try:
        found = accounts.account()
    except (sqlite3.Error, OSError) as error:
        return unreadable(accounts.path, error)
    except Unmigratable as error:
        print(error, file=sys.stderr)
        return NOT_READY
    if found is None:
        print(f"Aucun compte : le service ne démarre pas. Lance d'abord : {COMMAND} account create", file=sys.stderr)
        return NOT_READY
    try:  # avant d'écouter, sur les deux ports : une base non préparée ne sert rien
        owned.migrate(settings, accounts)
    except owned.MigrationError as error:
        print(error, "Le service ne démarre pas.", file=sys.stderr)
        return NOT_READY
    certificates = certificates_of(settings)
    if not certificates.ca.is_file():
        print(f"Aucun certificat : le service ne démarre pas. Lance d'abord : {COMMAND} cert create", file=sys.stderr)
        return NOT_READY
    certificates.renew_if_due()
    if not certificates.usable():
        print(f"Aucun certificat utilisable : le service ne démarre pas. Lance : {COMMAND} cert create",
              file=sys.stderr)
        return NOT_READY
    # La page range les clips dans le dossier des voix : les moteurs simulés doivent y travailler aussi. Celui du
    # vrai moteur est refusé par eux.
    engines = fake_engines(scenario=Scenario(seconds=args.simulate_seconds),
                           voice_dir=settings.voice_dir) if args.simulate else None
    app = create_app(settings, engines, accounts, certificates=certificates)
    try:
        asyncio.run(server.run(app, certificates, args.host, args.https_port, args.http_port, settings.names))
    except OSError as error:
        print(f"Impossible d'écouter sur {args.host}, port {args.http_port} : {error.strerror or error}. "
              "Le port est-il déjà pris ?", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    if args.command == "disk":
        return reserve.say(settings)
    if args.command == "serve":
        return serve_web(settings, args)
    if args.command == "account":
        if args.action == "adopt":
            return adopt(settings, args.uid)
        return manage_account(settings, args.action)
    if args.command == "cert":
        return manage_certificates(settings, args.action)
    if args.command == "cleanup":
        return show_cleanup(settings, args.days)
    if args.command == "voice":
        return voicecli.run(settings, args)
    if args.command == "password":
        from animeforge.accounts import COMMAND

        print(f"Cette commande n'existe plus. Utilise : {COMMAND} account create (la première fois), "
              f"ou {COMMAND} account password.", file=sys.stderr)
        return 1
    try:
        space = terminal_space(settings)
        if args.command == "write" and not args.simulate:
            return write_film(settings, space, args.idea)
        with closing(Database(settings.db_path)) as db:
            pipeline = Pipeline(settings, db, fake_engines(score=demo_score), lambda text: print(text, flush=True))
            if args.command == "write":
                write_storyboard(pipeline, space, args.idea)
            elif args.command == "read":
                known_project(db, space, args.project)
                show_storyboard(pipeline.storyboard(args.project))
            elif args.command in ("shorten", "split", "resume", "redo") and not space.owns(db, args.project):
                raise PipelineError(f"projet inconnu : {args.project}")
            elif args.command in ("shorten", "split") and terminal.is_film(settings, args.project):
                return edit_film(settings, space, args)
            elif args.command == "shorten":
                for note in pipeline.shorten(args.project, args.shot, args.number, args.text):
                    print(note)
                print(f"Plan {args.shot} corrigé.")
            elif args.command == "split":
                ident, notes = pipeline.split(args.project, args.shot)
                print(f"Nouveau plan {ident} après {args.shot}. À relire :")
                for note in notes:
                    print(" -", note)
                print(f"Lis : animeforge read {args.project}.")
            elif args.command == "status":
                show_status(db, args.project, space)
            elif args.command == "demo":
                ident, made = pipeline.render(args.idea)
                space.claim(db, ident)
                print("Film :", made)
            elif args.command == "resume":
                return resume_project(settings, pipeline, space, args)
            else:
                return redo_shot(settings, space, args)
    except Refused as error:
        print("Erreur :", error, file=sys.stderr)
        return 1
    except owned.MigrationError as error:
        print("Erreur :", error, file=sys.stderr)
        return 1
    except GpuBusy as error:
        print(error, file=sys.stderr)
        return 2
    except PipelineError as error:
        print("Erreur :", error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrompu. Ce qui était terminé est gardé ; rien n'est enregistré à moitié.", file=sys.stderr)
        return 130
    except (sqlite3.Error, OSError) as error:
        print(f"Erreur : impossible d'enregistrer ({error}). Vérifie la place libre sur le disque des projets, puis "
              "relance la commande.", file=sys.stderr)
        return 1
    return 0
