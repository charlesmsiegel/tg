from django.test import SimpleTestCase

from game import commands, models, rolls


class CommandContractTests(SimpleTestCase):
    def test_models_still_exports_the_native_parser(self):
        self.assertIs(models.process_message, commands.process_message)

    def test_roll_strip_accepts_the_registered_command_kinds(self):
        self.assertIs(rolls.KINDS, commands.COMMAND_KINDS)
        self.assertEqual(rolls.KINDS, frozenset(commands.DICE_COMMANDS))
