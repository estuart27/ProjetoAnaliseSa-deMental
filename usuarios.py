"""Gerencia usuários do painel pelo terminal.

  python usuarios.py listar
  python usuarios.py criar maria --nome "Dra. Maria" --papel psicologo
  python usuarios.py senha maria
"""
import argparse
import getpass
import sys

import auth
import database


def _pedir_senha() -> str:
    s1 = getpass.getpass("Senha: ")
    if len(s1) < 8:
        sys.exit("A senha precisa ter pelo menos 8 caracteres.")
    if s1 != getpass.getpass("Repita a senha: "):
        sys.exit("As senhas não conferem.")
    return s1


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("listar")
    c = sub.add_parser("criar")
    c.add_argument("usuario")
    c.add_argument("--nome", default="")
    c.add_argument("--papel", choices=["paciente", "psicologo"], default="paciente")
    s = sub.add_parser("senha")
    s.add_argument("usuario")
    a = ap.parse_args()

    database.init_db()
    if a.cmd == "listar":
        for u in database.listar_usuarios():
            print(f"{u['id']:>3}  {u['usuario']:<20} {u['papel']:<10} {u['nome']}")
    elif a.cmd == "criar":
        if database.get_usuario_por_nome(a.usuario):
            sys.exit("Esse usuário já existe.")
        database.criar_usuario(a.usuario, a.nome, auth.hash_senha(_pedir_senha()), a.papel)
        print("Usuário criado.")
    elif a.cmd == "senha":
        u = database.get_usuario_por_nome(a.usuario)
        if not u:
            sys.exit("Usuário não encontrado.")
        database.set_senha(u["id"], auth.hash_senha(_pedir_senha()))
        print("Senha alterada.")


if __name__ == "__main__":
    main()
