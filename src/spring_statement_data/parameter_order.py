"""Make policyengine-core list parameter files in name order.

policyengine-core 3.23.6 uprates parameters in the order it lists their files.
That order varies between machines, and in some orders benefit amounts are not
uprated. Import this module before policyengine_uk. The change stays in place,
as each Simulation can load the parameters again.
"""

import os
import sys

from policyengine_core.parameters import parameter_node


class _FilesInNameOrder:
    """The os module, with listdir in name order."""

    def __getattr__(self, name):
        return getattr(os, name)

    def listdir(self, path):
        return sorted(os.listdir(path))


parameter_node.os = _FilesInNameOrder()

# If the model came first, have it load its parameters again, in name order.
_model = sys.modules.get("policyengine_uk.tax_benefit_system")
if _model is not None:
    _model._processed_parameters_cache = None
