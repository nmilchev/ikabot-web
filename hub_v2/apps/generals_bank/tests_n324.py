"""N-324: a disabled character's bank is not listed, and a bank can be deleted from the list."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Account, GameAccount, Node
from apps.generals_bank.models import GeneralsBankConfig


class BankListTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("admin324", "a@example.com", "x")
        self.client.force_login(self.user)
        node = Node.objects.create(name="n324")
        self.account = Account.objects.create(label="lobby324", node=node, email="l324@example.com", password_enc="enc")
        self.on = GameAccount.objects.create(account=self.account, name="Ligada", lobby_account_id=1, server_id="s1-br", server_language="br", server_number=1, active=True)
        self.off = GameAccount.objects.create(account=self.account, name="Desligada", lobby_account_id=2, server_id="s2-br", server_language="br", server_number=2, active=False)
        self.bank_on = GeneralsBankConfig.objects.create(bank_game_account=self.on)
        self.bank_off = GeneralsBankConfig.objects.create(bank_game_account=self.off)

    def test_disabled_characters_bank_is_not_listed(self):
        page = self.client.get("/generais/").content.decode()
        self.assertIn("Ligada", page)
        self.assertNotIn("Desligada", page)

    def test_the_list_offers_delete_and_it_deletes(self):
        page = self.client.get("/generais/").content.decode()
        self.assertIn("/generais/%s/excluir/" % self.bank_on.pk, page)
        self.client.post("/generais/%s/excluir/" % self.bank_on.pk)
        self.assertFalse(GeneralsBankConfig.objects.filter(pk=self.bank_on.pk).exists())
